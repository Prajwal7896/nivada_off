
let officers=[];
let csrfToken=null;
const $=id=>document.getElementById(id);
const esc=value=>String(value??"—").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function message(text,type=""){ $("message").className=type; $("message").textContent=text; }
async function getToken(){
 if(csrfToken)return csrfToken;
 const response=await fetch("/api/csrf-token",{credentials:"same-origin"});
 if(!response.ok)throw new Error("Unable to obtain security token. Please log in again.");
 const data=await response.json();
 csrfToken=data.csrf_token||data.token||data.csrfToken;
 if(!csrfToken)throw new Error("CSRF token was not found in the server response.");
 return csrfToken;
}
async function api(url,options={}){
 const token=await getToken();
 const response=await fetch(url,{...options,credentials:"same-origin",headers:{
  ...(options.headers||{}),"X-CSRF-Token":token
 }});
 const text=await response.text();
 let data={};
 try{data=text?JSON.parse(text):{};}catch{data={detail:text};}
 if(!response.ok)throw new Error(data.detail||data.message||("Request failed: "+response.status));
 return data;
}
function fillFilters(){
 const departments=[...new Set(officers.map(o=>o.department).filter(Boolean))].sort();
 const professions=[...new Set(officers.map(o=>o.profession).filter(Boolean))].sort();
 $("department").innerHTML='<option value="">All departments</option>'+departments.map(x=>'<option value="'+esc(x)+'">'+esc(x)+'</option>').join("");
 $("profession").innerHTML='<option value="">All professions</option>'+professions.map(x=>'<option value="'+esc(x)+'">'+esc(x)+'</option>').join("");
}
function render(){
 const q=$("search").value.trim().toLowerCase();
 const dep=$("department").value,prof=$("profession").value;
 const filtered=officers.filter(o=>{
  const hay=[o.name,o.email,o.employee_code,o.department,o.profession].join(" ").toLowerCase();
  return (!q||hay.includes(q))&&(!dep||o.department===dep)&&(!prof||o.profession===prof);
 });
 $("total").textContent=officers.length;
 $("pending").textContent=officers.filter(o=>String(o.status).toLowerCase()==="pending").length;
 $("other").textContent=officers.filter(o=>["rejected","resubmission required"].includes(String(o.status).toLowerCase())).length;
 if(!filtered.length){
  $("officers").innerHTML='<div class="empty">No officer registrations match your filters.</div>';
  return;
 }
 $("officers").innerHTML=filtered.map(o=>{
  const docs=(o.documents||[]).map(d=>'<a target="_blank" rel="noopener" href="/api/admin/officers/'+encodeURIComponent(o.id)+'/documents/'+encodeURIComponent(d.id)+'">'+esc(d.type||"Document")+': '+esc(d.name)+'</a>').join("");
  return '<article class="officer"><div class="top"><div><div class="name">'+esc(o.name)+'</div><div class="email">'+esc(o.email)+'</div></div><span class="status">'+esc(o.status)+'</span></div>'+
  '<div class="details"><div class="detail"><small>Department</small><strong>'+esc(o.department)+'</strong></div><div class="detail"><small>Profession</small><strong>'+esc(o.profession)+'</strong></div><div class="detail"><small>Employee code</small><strong>'+esc(o.employee_code)+'</strong></div></div>'+
  (docs?'<div class="docs">'+docs+'</div>':'<div class="email">No documents attached.</div>')+
  '<label class="email" for="remarks-'+o.id+'">Admin remarks</label><textarea id="remarks-'+o.id+'" placeholder="Enter remarks (required for rejection or resubmission)..."></textarea>'+
  '<div class="actions"><button class="approve" onclick="submitReview('+o.id+',\'Approved\')">Approve</button><button class="reject" onclick="submitReview('+o.id+',\'Rejected\')">Reject</button><button class="review" onclick="submitReview('+o.id+',\'Under Review\')">Under Review</button><button class="resubmit" onclick="submitReview('+o.id+',\'Resubmission Required\')">Request Resubmission</button></div></article>';
 }).join("");
}
async function submitReview(id,status){
 const remarks=$("remarks-"+id).value.trim();
 if((status==="Rejected"||status==="Resubmission Required")&&!remarks){
  message("Please enter remarks before rejecting or requesting resubmission.","error");return;
 }
 if(!confirm("Confirm officer status: "+status+"?"))return;
 try{
  message("Submitting review...");
  const body=new URLSearchParams({status,remarks});
  await api("/api/admin/officers/"+id+"/verification",{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},body});
  message("Officer registration updated successfully.","success");
  await load();
 }catch(e){message(e.message,"error");}
}
let hospitals=[];

function hospitalMessage(text,type=""){
 const el=$("hospitalMessage");
 el.className="hospital-message "+type;
 el.textContent=text;
}

function renderHospitalDocuments(documents){
 if(!Array.isArray(documents)||!documents.length){
  return '<div class="email">No evidence documents uploaded.</div>';
 }
 return '<div class="hospital-docs">'+documents.map(d=>
  '<a href="'+esc(d.download_url)+'" target="_blank" rel="noopener">'+
  esc(d.type)+' ? '+esc(d.name)+'</a>'
 ).join("")+'</div>';
}

function renderHospitals(){
 if(!hospitals.length){
  $("hospitals").innerHTML='<div class="hospital-empty">No hospital registrations found.</div>';
  return;
 }

 $("hospitals").innerHTML=hospitals.map(h=>{
  const officer=h.registered_officer;
  const officerInfo=officer
   ? esc(officer.name)+' ? '+esc(officer.email)+' ? '+esc(officer.employee_code)+' ? '+esc(officer.phone)+' ? '+esc(officer.department)
   : 'No registering officer information available';

  const services=Array.isArray(h.services)?h.services:[];
  const serviceHtml=services.length?services.map(s=>
   '<div class="service-card">'+
    '<h4>'+esc(s.service_type)+' ? '+esc(s.verification_status)+'</h4>'+
    '<div class="hospital-meta">'+
     '<div><strong>Description:</strong> '+esc(s.description)+'</div>'+
     '<div><strong>Specialties:</strong> '+esc((s.professions||[]).join(", ")||"None specified")+'</div>'+
     '<div><strong>Availability:</strong> '+esc(s.availability)+'</div>'+
     '<div><strong>Verification remarks:</strong> '+esc(s.verification_remarks||"?")+'</div>'+
    '</div>'+
    '<strong>Service evidence</strong>'+
    renderHospitalDocuments(s.evidence)+
    '<label for="service-remarks-'+s.id+'">Service review remarks</label>'+
    '<textarea class="hospital-remarks" id="service-remarks-'+s.id+'" placeholder="Enter remarks for this service..."></textarea>'+
    '<div class="hospital-actions">'+
     '<button class="approve" onclick="submitServiceReview('+s.id+',\'Verified\')">Verify Service</button>'+
     '<button class="review" onclick="submitServiceReview('+s.id+',\'Under Review\')">Under Review</button>'+
     '<button class="reject" onclick="submitServiceReview('+s.id+',\'Rejected\')">Reject Service</button>'+
     '<button onclick="submitServiceReview('+s.id+',\'Pending\')">Set Pending</button>'+
    '</div>'+
   '</div>'
  ).join(""):'<div class="email">No services registered.</div>';

  return '<article class="hospital-card">'+
   '<h3>'+esc(h.name)+'</h3>'+
   '<div class="hospital-meta">'+
    '<div><strong>Address:</strong> '+esc(h.address)+'</div>'+
    '<div><strong>Phone:</strong> '+esc(h.phone)+'</div>'+
    '<div><strong>Coordinates:</strong> '+esc(h.latitude)+', '+esc(h.longitude)+'</div>'+
    '<div><strong>Hospital status:</strong> '+esc(h.verification_status)+'</div>'+
    '<div><strong>Registered by:</strong> '+officerInfo+'</div>'+
   '</div>'+
   '<strong>Facility registration evidence</strong>'+
   renderHospitalDocuments(h.facility_evidence)+
   '<label for="hospital-remarks-'+h.id+'">Hospital review remarks</label>'+
   '<textarea class="hospital-remarks" id="hospital-remarks-'+h.id+'" placeholder="Enter hospital review remarks..."></textarea>'+
   '<div class="hospital-actions">'+
    '<button class="approve" onclick="submitHospitalReview('+h.id+',\'Approved\')">Approve Hospital</button>'+
    '<button class="review" onclick="submitHospitalReview('+h.id+',\'Under Review\')">Under Review</button>'+
    '<button class="reject" onclick="submitHospitalReview('+h.id+',\'Rejected\')">Reject Hospital</button>'+
    '<button class="resubmit" onclick="submitHospitalReview('+h.id+',\'Resubmission Required\')">Request Resubmission</button>'+
   '</div>'+
   '<div class="hospital-services"><h4>Registered Services ('+services.length+')</h4>'+serviceHtml+'</div>'+
  '</article>';
 }).join("");
}

async function loadHospitals(){
 try{
  hospitalMessage("Loading hospital registrations...");
  const data=await api("/api/admin/hospitals");
  hospitals=Array.isArray(data)?data:[];
  renderHospitals();
  hospitalMessage("Loaded "+hospitals.length+" hospital registrations.","success");
 }catch(e){
  hospitalMessage("Unable to load hospitals: "+e.message,"error");
 }
}

async function submitHospitalReview(id,status){
 const remarks=$("hospital-remarks-"+id).value.trim();
 if(["Rejected","Resubmission Required"].includes(status)&&!remarks){
  hospitalMessage("Remarks are required for rejection or resubmission.","error");
  return;
 }
 if(!confirm("Confirm hospital status: "+status+"?"))return;

 try{
  hospitalMessage("Submitting hospital review...");
  await api("/api/admin/hospitals/"+id+"/verification",{
   method:"POST",
   headers:{"Content-Type":"application/json"},
   body:JSON.stringify({status,remarks})
  });
  hospitalMessage("Hospital review updated successfully.","success");
  await loadHospitals();
 }catch(e){
  hospitalMessage("Hospital review failed: "+e.message,"error");
 }
}

async function submitServiceReview(id,status){
 const remarks=$("service-remarks-"+id).value.trim();
 if(status==="Rejected"&&!remarks){
  hospitalMessage("Remarks are required when rejecting a service.","error");
  return;
 }
 if(!confirm("Confirm service status: "+status+"?"))return;

 try{
  hospitalMessage("Submitting service review...");
  await api("/api/admin/hospital-services/"+id+"/verification",{
   method:"POST",
   headers:{"Content-Type":"application/json"},
   body:JSON.stringify({status,remarks})
  });
  hospitalMessage("Service review updated successfully.","success");
  await loadHospitals();
 }catch(e){
  hospitalMessage("Service review failed: "+e.message,"error");
 }
}

async function logout(){
 if(!confirm("Are you sure you want to logout?")) return;
 try{
  await api("/officer/logout",{method:"POST"});
  window.location.href="/officer/login";
 }catch(e){
  message("Logout failed: "+e.message,"error");
 }
}
async function load(){
 try{
  message("Loading all officer registrations...");
  const data=await api("/api/admin/review-queue");
  officers=Array.isArray(data.officers)?data.officers:[];
  fillFilters();render();
  message("Loaded "+officers.length+" officer registrations across all departments.","success");
 }catch(e){message(e.message,"error");}
}
load();
loadHospitals();
