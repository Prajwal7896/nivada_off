import os
import pickle
import numpy as np
import onnxruntime as ort

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session
from functools import lru_cache
from prometheus_client import Counter, Histogram , Gauge
import time
from backend.app.complaint.decode import get_admin_location
from backend.app.security.rate_limit import limiter
from backend.app.db.db import get_db
from backend.app.db.model import User, Complaint, ComplaintAIJob, ComplaintCategory, Department, Admin, PredictionLog

from backend.app.db.cache import invalidate_complaint_cache_async
from backend.app.complaint.ai_tasks import process_complaint_ai_job

router = APIRouter(prefix="/api", tags=["Complaints"])
from huggingface_hub import hf_hub_download
from transformers import AutoTokenizer

HF_REPO_ID = "sage7896/Nivada"
HF_SUBFOLDER = "production_model/model"

prediction_counter = Counter(
    "nivada_predictions_total",
    "Total number of ML predictions"
)

prediction_category_counter = Counter(
    "nivada_predictions_by_category_total",
    "Predictions by category",
    ["category"]
)

prediction_error_counter = Counter(
    "nivada_prediction_errors_total",
    "Total number of ML prediction errors"
)

prediction_confidence = Histogram(
    "nivada_prediction_confidence",
    "ML prediction confidence"
)

prediction_latency = Histogram(
    "nivada_prediction_latency_seconds",
    "ML prediction latency"
)

low_confidence_counter = Counter(
    "nivada_low_confidence_predictions_total",
    "Predictions with confidence below threshold"
)

model_info = Gauge(
    "nivada_model_info",
    "Currently deployed Nivada ML model",
    ["model_version"]
)

model_info.labels(model_version="2").set(1)

BASE_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../../model/model_2")
)

MODEL_PATH = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        "../../../production_model/model/model.onnx"
    )
)

TOKENIZER_PATH = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        "../../../production_model/model"
    )
)

ENCODER_PATH = os.path.join(
    BASE_DIR,
    "label_encoder1.pkl"
)

@lru_cache(maxsize=1)
def get_tokenizer():
    return AutoTokenizer.from_pretrained(
        HF_REPO_ID,
        subfolder=HF_SUBFOLDER
    )


@lru_cache(maxsize=1)
def get_onnx_session():
    model_path = hf_hub_download(
        repo_id=HF_REPO_ID,
        filename=f"{HF_SUBFOLDER}/model.onnx"
    )

    return ort.InferenceSession(
        model_path,
        providers=["CPUExecutionProvider"]
    )


@lru_cache(maxsize=1)
def get_label_encoder():
    encoder_path = hf_hub_download(
        repo_id=HF_REPO_ID,
        filename=f"{HF_SUBFOLDER}/label_encoder1.pkl"
    )

    with open(encoder_path, "rb") as f:
        return pickle.load(f)


def predict_category(text: str):
    start_time = time.time()

    try:
        inputs = get_tokenizer()(
            text,
            return_tensors="np",
            truncation=True,
            max_length=128
        )

        ort_inputs = {
            "input_ids": inputs["input_ids"].astype(np.int64),
            "attention_mask": inputs["attention_mask"].astype(np.int64)
        }

        logits = get_onnx_session().run(
            ["logits"],
            ort_inputs
        )[0]

        probabilities = np.exp(
            logits - np.max(logits, axis=1, keepdims=True)
        )

        probabilities = probabilities / np.sum(
            probabilities,
            axis=1,
            keepdims=True
        )

        predicted_id = int(
            np.argmax(probabilities, axis=1)[0]
        )

        confidence = float(
            probabilities[0, predicted_id]
        )

        category_name = get_label_encoder().inverse_transform(
            [predicted_id]
        )[0]

        if confidence < 0.60:
            low_confidence_counter.inc()
            category_name = "Other"

        prediction_category_counter.labels(
            category=category_name
        ).inc()
        
        prediction_counter.inc()
        print("PREDICTION FUNCTION CALLED")
        print("COUNTER BEFORE:", prediction_counter._value.get())
        prediction_confidence.observe(confidence)
        prediction_latency.observe(time.time() - start_time)

        return category_name, confidence
    
    except Exception:
        prediction_error_counter.inc()
        raise


def get_department_name(category_name: str):
    mapping = {
        "Animal and Stray Issues": "Animal Control",
        "Construction": "Building and Construction",
        "Documents": "Municipal Administration",
        "Drainage and Sewage": "Drainage and Sewerage",
        "Education": "Education",
        "Electricity": "Electricity",
        "Environment": "Environment",
        "Fire Emergency": "Fire and Emergency Services",
        "Healthcare": "Public Health",
        "Housing Properties": "Urban Planning",
        "Internet": "Municipal Administration",
        "Parking and Traffic": "Traffic Management",
        "Police": "Police",
        "Road": "Roads and Infrastructure",
        "Waste": "Waste Management",
        "Other": "Municipal Administration",
        "Water": "Water Supply"
    }

    return mapping.get(category_name)


def find_assigned_admin(
    db: Session,
    department_id: int,
    village_id: int | None,
    taluka_id: int | None,
    district_id: int | None
):
    def choose_least_loaded(location_column, location_id):
        if location_id is None:
            return None

        officers = db.query(Admin).filter(
            Admin.role == "officer",
            Admin.department_id == department_id,
            location_column == location_id
        ).all()

        if not officers:
            return None

        workloads = []

        for officer in officers:
            active_count = db.query(Complaint.id).filter(
                Complaint.assigned_admin_id == officer.id,
                Complaint.status.in_(["pending", "in_progress"])
            ).count()

            workloads.append((active_count, officer.id, officer))

        workloads.sort(key=lambda item: (item[0], item[1]))

        selected = workloads[0]

        logger.info(
            "OFFICER_WORKLOAD department_id=%s location_id=%s selected_officer=%s active_complaints=%s",
            department_id,
            location_id,
            selected[1],
            selected[0]
        )

        return selected[2]

    admin = choose_least_loaded(Admin.village_id, village_id)
    if admin:
        return admin

    admin = choose_least_loaded(Admin.taluka_id, taluka_id)
    if admin:
        return admin

    admin = choose_least_loaded(Admin.district_id, district_id)
    if admin:
        return admin

    return None


@router.post("/complaints")
@limiter.limit("5/minute")
async def create_complaint(
    request: Request,
    background_tasks: BackgroundTasks,
    description: str = Form(...),
    address: str = Form(...),
    waste_location_type: str | None = Form(None),
    latitude: float | None = Form(None),
    longitude: float | None = Form(None),
    country_id: int | None = Form(None),
    state_id: int | None = Form(None),
    district_id: int | None = Form(None),
    taluka_id: int | None = Form(None),
    village_id: int | None = Form(None),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db)
):
    print("CREATE_COMPLAINT CALLED")
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="User is not logged in"
        )

    user = db.query(User).filter(
        User.id == user_id
    ).first()

    if not user:
        raise HTTPException(
            status_code=401,
            detail="User not found"
        )

    description = description.strip()
    address = address.strip()
    waste_location_type = (
        waste_location_type.strip()
        if isinstance(waste_location_type, str) and waste_location_type.strip()
        else None
    )

    if waste_location_type not in (None, "Household", "Public Place"):
        raise HTTPException(
            status_code=400,
            detail="Waste location type must be Household or Public Place"
        )

    if len(description) < 10 or len(description) > 2000:
        raise HTTPException(
            status_code=400,
            detail="Complaint description must contain 10 to 2000 characters"
        )

    if len(address) > 300:
        raise HTTPException(
            status_code=400,
            detail="Address cannot exceed 300 characters"
        )

    if not address:
        raise HTTPException(
            status_code=400,
            detail="Address is required"
        )

    if any(ord(ch) < 32 and ch not in "\\t\\n\\r" for ch in description + address):
        raise HTTPException(
            status_code=400,
            detail="Description or address contains invalid control characters"
        )

    if (latitude is None) != (longitude is None):
        raise HTTPException(
            status_code=400,
            detail="Latitude and longitude must be provided together"
        )

    if latitude is not None and longitude is not None:
        if not (-90 <= latitude <= 90):
            raise HTTPException(
                status_code=400,
                detail="Latitude must be between -90 and 90"
            )

        if not (-180 <= longitude <= 180):
            raise HTTPException(
                status_code=400,
                detail="Longitude must be between -180 and 180"
            )
        location = get_admin_location(
            db,
            latitude,
            longitude
        )

        if not location:
            raise HTTPException(
                status_code=400,
                detail="Unable to determine village from the given coordinates"
            )

        country_id = location["country_id"]
        state_id = location["state_id"]
        district_id = location["district_id"]
        taluka_id = location["taluka_id"]
        village_id = location["village_id"]

    # When GPS is unavailable, use the authenticated citizen's
    # registered village as the authoritative complaint location.
    if latitude is None and longitude is None and user.village_id is not None:
        from backend.app.db.model import Village, Taluka, District, State

        village = db.query(Village).filter(
            Village.id == user.village_id
        ).first()

        if not village:
            raise HTTPException(
                status_code=400,
                detail="Your registered village could not be found. Update your profile."
            )

        village_id = village.id
        taluka_id = village.taluka_id

        taluka = db.query(Taluka).filter(
            Taluka.id == taluka_id
        ).first() if taluka_id is not None else None

        if taluka:
            district_id = taluka.district_id

            district = db.query(District).filter(
                District.id == district_id
            ).first() if district_id is not None else None

            if district:
                state_id = district.state_id

                state = db.query(State).filter(
                    State.id == state_id
                ).first() if state_id is not None else None

                if state:
                    country_id = state.country_id

    image_path = None

    if image:
        allowed_types = {
            "image/jpeg", "image/jpg", "image/png", "image/webp"
        }

        if (image.content_type or "").lower() not in allowed_types:
            raise HTTPException(
                status_code=400,
                detail="Only JPG, JPEG, PNG and WEBP images are allowed"
            )

        image_data = await image.read(5 * 1024 * 1024 + 1)

        if not image_data:
            raise HTTPException(status_code=400, detail="Image cannot be empty")

        if len(image_data) > 5 * 1024 * 1024:
            raise HTTPException(
                status_code=400,
                detail="Image size cannot exceed 5 MB"
            )

        signatures = {
            "image/jpeg": (b"\\xff\\xd8\\xff", ".jpg"),
            "image/png": (b"\\x89PNG\\r\\n\\x1a\\n", ".png"),
            "image/webp": (b"RIFF", ".webp")
        }

        detected_type = None
        extension = None

        for mime, (signature, ext) in signatures.items():
            if image_data.startswith(signature):
                if mime == "image/webp":
                    if len(image_data) >= 12 and image_data[8:12] == b"WEBP":
                        detected_type, extension = mime, ext
                else:
                    detected_type, extension = mime, ext
                break

        if not detected_type:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is not a supported image"
            )

        if detected_type != ("image/jpeg" if image.content_type.lower() == "image/jpg" else image.content_type.lower()):
            raise HTTPException(
                status_code=400,
                detail="Image content does not match its declared file type"
            )

        upload_dir = os.path.abspath(
            os.path.join(
                os.path.dirname(__file__),
                "../../uploads/complaints"
            )
        )
        os.makedirs(upload_dir, exist_ok=True)

        filename = f"user_{user_id}_{os.urandom(16).hex()}{extension}"
        image_path = os.path.join(upload_dir, filename)

        with open(image_path, "xb") as f:
            f.write(image_data)

    complaint = Complaint(
        user_id=user_id,
        category_id=None,
        department_id=None,
        assigned_admin_id=None,
        complaint_text=description,
        address=address,
        latitude=latitude,
        longitude=longitude,
        country_id=country_id,
        state_id=state_id,
        district_id=district_id,
        taluka_id=taluka_id,
        village_id=village_id,
        waste_location_type=waste_location_type,
        image_path=image_path,
        status="pending",
        priority="medium",
        ai_confidence=None,
        ai_status="queued"
    )

    try:
        db.add(complaint)
        db.flush()

        ai_job = ComplaintAIJob(
            complaint_id=complaint.id,
            status="queued",
            attempts=0,
            max_attempts=5
        )
        db.add(ai_job)

        db.commit()
        db.refresh(complaint)

    except Exception:
        db.rollback()

        if image_path and os.path.exists(image_path):
            try:
                os.remove(image_path)
            except OSError:
                pass

        raise

    await invalidate_complaint_cache_async()

    # Process this complaint's AI job after the response is sent.
    background_tasks.add_task(process_complaint_ai_job, complaint.id)

    return {
        "success": True,
        "complaint_id": complaint.id,
        "complaint_number": f"NVD-{complaint.id:06d}",
        "category": None,
        "category_id": None,
        "department": None,
        "department_id": None,
        "assigned_admin_id": None,
        "country_id": country_id,
        "state_id": state_id,
        "district_id": district_id,
        "taluka_id": taluka_id,
        "village_id": village_id,
        "confidence": None,
        "status": complaint.status,
        "ai_status": complaint.ai_status
    }


@router.get("/prediction-logs")
def get_prediction_logs(
    request: Request,
    db: Session = Depends(get_db)
):
    officer_id = request.session.get("admin_id")

    if not officer_id:
        raise HTTPException(
            status_code=401,
            detail="Authentication required"
        )

    officer = db.query(Admin).filter(
        Admin.id == officer_id,
        Admin.role == "officer"
    ).first()

    if not officer:
        raise HTTPException(
            status_code=403,
            detail="Access denied"
        )

    logs = (
        db.query(PredictionLog)
        .order_by(PredictionLog.created_at.desc())
        .limit(100)
        .all()
    )

    return [
        {
            "id": log.id,
            "complaint_id": log.complaint_id,
            "predicted_category": log.predicted_category,
            "confidence": log.confidence,
            "model_version": log.model_version,
            "created_at": log.created_at
        }
        for log in logs
    ]

