"""Department keyed profession options. Keys match existing department records by name."""

PROFESSIONS = {
    "health": ["Doctor", "Nurse", "Pharmacist", "Surgeon", "Paramedic", "Lab Technician", "Physiotherapist", "Radiologist", "Dentist", "Other"],
    "education": ["Teacher", "Professor", "Lecturer", "Counselor", "Other"],
    "transport": ["Driver", "Transport Engineer", "Traffic Officer", "Transport Inspector", "Other"],
    "electricity": ["Electrical Engineer", "Electrician", "Technician", "Other"],
    "water supply": ["Water Engineer", "Water Quality Technician", "Plumber", "Other"],
    "sanitation": ["Sanitation Worker", "Environmental Officer", "Waste Management Professional", "Other"],
}

# Public Health shares the existing Health department profession options.
PROFESSIONS["public health"] = PROFESSIONS["health"]


def options_for(department_name: str) -> list[str]:
    return PROFESSIONS.get((department_name or "").strip().casefold(), [])
