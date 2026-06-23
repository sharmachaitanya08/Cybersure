from flask import Flask, request, jsonify, send_file, make_response
from flask_cors import CORS
import requests
import json
import os
import re
from dotenv import load_dotenv
from fir_prompt import build_prompt
from pdf_generator import generate_pdf
from database import get_db, init_db
from datetime import datetime
import pytz


load_dotenv()

app = Flask(__name__)
CORS(app)

try:
    init_db()
except Exception as e:
    print("DB init skipped:", e)


# =========================================================
# AUTO FIX JSON
# =========================================================
def auto_fix_json(text: str) -> str:
    if not text:
        return ""
    text = text.strip()
    start = text.find("{")
    if start != -1:
        text = text[start:]
    if text.startswith("{") and not text.endswith("}"):
        text += "}"
    return text


# =========================================================
# SAFE JSON LOAD
# =========================================================
def safe_json_loads(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        cleaned = re.sub(r",\s*}", "}", text)
        cleaned = re.sub(r",\s*]", "]", cleaned)
        return json.loads(cleaned)


# =========================================================
# INPUT VALIDATION
# =========================================================
def validate_input(data):
    errors = []

    name = data.get("name", "").strip()
    mobile = data.get("mobile", "").strip()
    pincode = data.get("pincode", "").strip()
    incident = data.get("incident", "").strip()

    if not name:
        errors.append("Name is required")
    elif len(name) < 3:
        errors.append("Name must be at least 3 characters")

    if not mobile:
        errors.append("Mobile number is required")
    elif not re.match(r"^[6-9]\d{9}$", mobile):
        errors.append("Enter a valid 10-digit Indian mobile number")

    if not pincode:
        errors.append("Pincode is required")
    elif not re.match(r"^\d{6}$", pincode):
        errors.append("Enter a valid 6-digit pincode")

    if not incident:
        errors.append("Incident description is required")
    elif len(incident) < 30:
        errors.append("Please describe the incident in at least 30 characters")
    elif len(incident) > 3000:
        errors.append("Incident description too long (max 3000 characters)")

    return errors


# =========================================================
# HEALTH CHECK
# =========================================================
@app.route("/safe", methods=["GET"])
def safe():
    return jsonify({
        "status": "OK",
        "message": "Server is running",
        "endpoint": "/generate-fir (POST)"
    })


# =========================================================
# NATIONAL HELPLINE DIRECTORY
# =========================================================
HELPLINE_DIRECTORY = {
    "cyber_financial_fraud": [
        {"name": "National Cyber Crime Helpline", "number": "1930", "desc": "24x7 toll-free. Report online fraud, hacking, OTP/UPI scams, harassment."},
        {"name": "National Cybercrime Reporting Portal", "url": "https://cybercrime.gov.in", "desc": "File a detailed complaint online."},
        {"name": "RBI / Bank Fraud Helpline", "number": "14440", "desc": "Contact your bank's fraud helpline to block the account immediately."},
        {"name": "Sanchar Saathi - Report Fraud Calls/SMS", "number": "1909", "desc": "Block suspicious mobile connections and report spoofed calls."},
        {"name": "CEIR - Lost/Stolen Mobile Blocking", "url": "https://www.ceir.gov.in", "desc": "Block and track a lost or stolen phone."}
    ],
    "police_emergency": [
        {"name": "Emergency Response Support System", "number": "112", "desc": "Single pan-India emergency number - police, fire, medical."},
        {"name": "Police Helpline", "number": "100", "desc": "Direct police control room contact."},
        {"name": "Fire Emergency", "number": "101", "desc": "Fire and rescue services."},
        {"name": "Ambulance", "number": "108", "desc": "Medical emergency transport."},
        {"name": "Disaster Management (NDMA)", "number": "1078", "desc": "National disaster response and helpline."},
        {"name": "Railway Security / Medical Helpline", "number": "139", "desc": "Emergencies on board trains or at railway stations."}
    ],
    "women_child_safety": [
        {"name": "Women Helpline", "number": "1091", "desc": "24x7 toll-free, linked with ERSS-112."},
        {"name": "NCW Women Helpline", "number": "14490", "desc": "National Commission for Women - complaints and counselling."},
        {"name": "Child Helpline (CHILDLINE)", "number": "1098", "desc": "24x7 for any child in distress, abuse, or in need of care."},
        {"name": "Domestic Violence - One Stop Centre", "number": "181", "desc": "Integrated support for women affected by violence."}
    ],
    "health_disaster": [
        {"name": "Senior Citizens Helpline", "number": "14567", "desc": "All-India Elder Line - abuse, neglect, emergency support."},
        {"name": "Persons with Disabilities Helpline", "number": "14456", "desc": "Support and grievance redressal."},
        {"name": "Mental Health / Suicide Prevention (KIRAN)", "number": "1800-599-0019", "desc": "24x7 toll-free mental health helpline."},
        {"name": "Blood Availability (eRaktKosh)", "number": "104", "desc": "Locate blood banks and availability nationwide."},
        {"name": "National Human Rights Commission", "number": "14433", "desc": "Report human rights violations."}
    ],
    "rajasthan_state": [
        {"name": "Rajasthan Cyber Crime Helpline", "number": "1930", "desc": "National cyber helpline, routed via Rajasthan Police Cyber Cell."},
        {"name": "Rajasthan Police WhatsApp Helpline 1", "number": "+91 92560 01930", "desc": "Cyber fraud assistance via WhatsApp."},
        {"name": "Rajasthan Police WhatsApp Helpline 2", "number": "+91 92575 10100", "desc": "Alternate WhatsApp line for cyber help desks statewide."},
        {"name": "Cyber Crime Police Station, Jaipur", "email": "cybercell-rj@nic.in", "desc": "Police Commissionerate, Lal Kothi, Tonk Road, Jaipur."},
        {"name": "Rajasthan Police Control Room", "number": "0141-2741322", "desc": "General police assistance and emergency dispatch."}
    ],
    "other_citizen_services": [
        {"name": "Consumer Helpline", "number": "1915", "desc": "Consumer grievance redressal."},
        {"name": "UIDAI Aadhaar Helpline", "number": "1947", "desc": "Aadhaar-related queries, fraud, and grievances."},
        {"name": "Income Tax / PAN Grievance", "number": "1800-180-1961", "desc": "Tax fraud, PAN misuse, and related complaints."},
        {"name": "Anti-Ragging Helpline", "number": "1800-180-5522", "desc": "24x7 toll-free for ragging incidents."}
    ]
}


@app.route("/helplines", methods=["GET"])
def get_helplines():
    """
    Returns the structured national + Rajasthan state helpline directory.
    Numbers verified against official government sources; consumers of this
    API should periodically re-verify against cybercrime.gov.in / india.gov.in
    as routing can occasionally change.
    """
    return jsonify({
        "status": "success",
        "updated": "2026-06",
        "categories": HELPLINE_DIRECTORY
    })


# =========================================================
# PDF DOWNLOAD
# =========================================================
@app.route("/download/<path:filename>", methods=["GET"])
def download_pdf(filename):
    if not os.path.exists(filename):
        return jsonify({"error": "PDF file not found"}), 404
    return send_file(filename, as_attachment=False)


# =========================================================
# FIR GENERATION API
# =========================================================
@app.route("/generate-fir", methods=["POST"])
def generate_fir():
    try:
        data = request.json
        print("DATA FROM BROWSER:", data)

        if not data:
            return jsonify({"error": "No JSON body received"}), 400

        # ---------------- Validate Input ----------------
        errors = validate_input(data)
        if errors:
            return jsonify({"error": "Validation failed", "details": errors}), 400

        # ---------------- Build Prompt ----------------
        prompt = build_prompt(data)

        # ---------------- Call Groq API ----------------
        groq_key = os.getenv("Groq_api")
        if not groq_key:
            return jsonify({"error": "Groq API key not configured on server"}), 500

        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {groq_key}",
                "Content-Type": "application/json"
            },
            json={
                "model": "llama-3.3-70b-versatile",
                "messages": [
                    {
                        "role": "system",
                        "content": "Return ONLY valid raw JSON. No explanation. No extra text."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                "temperature": 0.1,
                "max_tokens": 700
            },
            timeout=40
        )

        if response.status_code != 200:
            return jsonify({
                "error": "LLM API failed",
                "details": response.text
            }), 500

        # ---------------- READ AI OUTPUT ----------------
        ai_text = response.json()["choices"][0]["message"]["content"]

        # ---------------- FIX & PARSE JSON ----------------
        ai_text = auto_fix_json(ai_text)

        try:
            fir_json = safe_json_loads(ai_text)
        except Exception as e:
            return jsonify({
                "error": "Invalid JSON returned by AI",
                "raw_ai_response": ai_text,
                "details": str(e)
            }), 500

        # ---------------- VALIDATION ----------------
        required_keys = ["crime_type", "ipc_sections", "bns_sections", "it_act_sections", "fir_text"]
        missing = [k for k in required_keys if k not in fir_json]
        if missing:
            return jsonify({
                "error": "AI JSON missing required keys",
                "missing": missing,
                "parsed_json": fir_json
            }), 500

        # ---------------- MERGE FRONTEND DATA ----------------
        fir_json["name"] = data.get("name", "").strip()
        fir_json["mobile"] = data.get("mobile", "").strip()
        fir_json["address"] = data.get("address", "").strip()
        fir_json["pincode"] = data.get("pincode", "").strip()

        # ---------------- GENERATE PDF ----------------
        pdf_path, lr_no = generate_pdf(fir_json)

        if not pdf_path or not os.path.exists(pdf_path):
            return jsonify({"error": "PDF generation failed"}), 500

        # --------- CREATE IST TIMESTAMP ----------
        ist = pytz.timezone("Asia/Kolkata")
        created_at = datetime.now(ist).strftime("%Y-%m-%d %H:%M:%S")

        # ================= SAVE TO DB =================
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("""
        INSERT INTO fir_cases (
        lr_no, name, mobile, address, pincode,
        incident, pdf_path, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            lr_no,
            fir_json.get("name"),
            fir_json.get("mobile"),
            fir_json.get("address"),
            fir_json.get("pincode"),
            data.get("incident"),
            pdf_path,
            created_at
        ))
        conn.commit()
        conn.close()

        # ---------------- SUCCESS ----------------
        return jsonify({
            "status": "success",
            "crime_type": fir_json.get("crime_type"),
            "ipc_sections": fir_json.get("ipc_sections", []),
            "bns_sections": fir_json.get("bns_sections", []),
            "it_act_sections": fir_json.get("it_act_sections", []),
            "pdf": pdf_path
        })

    except Exception as e:
        return jsonify({
            "error": "Server error",
            "details": str(e)
        }), 500


# =========================================================
# VIEW ALL RECORDS
# =========================================================
@app.route("/records", methods=["GET"])
def view_fir_records():
    conn = get_db()
    rows = conn.execute("""
        SELECT lr_no, name, mobile, address, pincode,
               incident, pdf_path, created_at
        FROM fir_cases
        ORDER BY created_at DESC
    """).fetchall()
    conn.close()

    base_url = request.host_url.rstrip("/")
    results = []
    for row in rows:
        results.append({
            "lr_no": row["lr_no"],
            "name": row["name"],
            "mobile": row["mobile"],
            "address": row["address"],
            "pincode": row["pincode"],
            "incident": row["incident"],
            "pdf_url": f"{base_url}/download/{row['pdf_path']}",
            "created_at": row["created_at"]
        })

    return jsonify(results)


# =========================================================
# DELETE ALL (Protected with secret key)
# =========================================================
@app.route("/delete", methods=["DELETE"])
def reset_system():
    secret = request.headers.get("X-Admin-Key", "")
    admin_key = os.getenv("ADMIN_KEY", "")

    if not admin_key or secret != admin_key:
        return jsonify({"error": "Unauthorized"}), 401

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM fir_cases")
    conn.commit()
    conn.close()

    pdf_dir = "generated_fir"
    deleted = 0
    if os.path.exists(pdf_dir):
        for f in os.listdir(pdf_dir):
            if f.lower().endswith(".pdf"):
                os.remove(os.path.join(pdf_dir, f))
                deleted += 1

    return jsonify({
        "status": "success",
        "message": f"Database and {deleted} PDFs cleared"
    })


# =========================================================
# RUN SERVER
# =========================================================
if __name__ == "__main__":
    app.run(port=5000, debug=True)
