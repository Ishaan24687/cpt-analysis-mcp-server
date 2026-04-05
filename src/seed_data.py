"""
Seed the database with realistic healthcare data.

CPT codes, Medicare rates, and denial reason codes are based on real
CMS fee schedules and CARC/RARC code sets. The claims and payer rates
are synthetic but calibrated to match distributions I've seen in
production PBM systems.
"""

import random
from datetime import datetime, timedelta

import numpy as np

from src.database import get_connection, init_schema

RANDOM_SEED = 42

# Real CPT codes with approximate 2024 Medicare national rates
CPT_CODES = [
    # Evaluation & Management
    ("99202", "Office visit, new patient, low complexity", "evaluation_management", "office_visit", 76.15, 1.44, 0.97, 0.07),
    ("99203", "Office visit, new patient, moderate complexity", "evaluation_management", "office_visit", 114.55, 2.17, 1.47, 0.10),
    ("99204", "Office visit, new patient, moderate-high complexity", "evaluation_management", "office_visit", 172.48, 3.28, 2.22, 0.14),
    ("99205", "Office visit, new patient, high complexity", "evaluation_management", "office_visit", 221.31, 4.20, 2.85, 0.18),
    ("99211", "Office visit, established patient, minimal", "evaluation_management", "office_visit", 25.10, 0.36, 0.44, 0.02),
    ("99212", "Office visit, established patient, straightforward", "evaluation_management", "office_visit", 57.15, 1.08, 0.73, 0.05),
    ("99213", "Office visit, established patient, low complexity", "evaluation_management", "office_visit", 97.52, 1.85, 1.26, 0.08),
    ("99214", "Office visit, established patient, moderate complexity", "evaluation_management", "office_visit", 143.81, 2.73, 1.86, 0.12),
    ("99215", "Office visit, established patient, high complexity", "evaluation_management", "office_visit", 193.34, 3.68, 2.50, 0.16),
    ("99221", "Initial hospital visit, low complexity", "evaluation_management", "inpatient", 113.42, 2.15, 1.46, 0.10),
    ("99222", "Initial hospital visit, moderate complexity", "evaluation_management", "inpatient", 155.89, 2.96, 2.01, 0.13),
    ("99223", "Initial hospital visit, high complexity", "evaluation_management", "inpatient", 209.14, 3.97, 2.70, 0.18),
    ("99231", "Subsequent hospital visit, low complexity", "evaluation_management", "inpatient", 49.21, 0.93, 0.63, 0.04),
    ("99232", "Subsequent hospital visit, moderate complexity", "evaluation_management", "inpatient", 85.47, 1.62, 1.10, 0.07),
    ("99233", "Subsequent hospital visit, high complexity", "evaluation_management", "inpatient", 122.86, 2.33, 1.59, 0.10),
    ("99281", "Emergency department visit, minimal", "evaluation_management", "emergency", 22.63, 0.43, 0.29, 0.03),
    ("99282", "Emergency department visit, low-moderate", "evaluation_management", "emergency", 48.47, 0.92, 0.62, 0.06),
    ("99283", "Emergency department visit, moderate", "evaluation_management", "emergency", 78.36, 1.49, 1.01, 0.10),
    ("99284", "Emergency department visit, high", "evaluation_management", "emergency", 133.18, 2.53, 1.72, 0.16),
    ("99285", "Emergency department visit, highest", "evaluation_management", "emergency", 190.22, 3.61, 2.45, 0.24),

    # Surgery - Orthopedic
    ("27447", "Total knee arthroplasty", "surgery", "orthopedic", 1523.40, 22.91, 14.73, 4.55),
    ("27130", "Total hip arthroplasty", "surgery", "orthopedic", 1532.85, 23.05, 14.82, 4.60),
    ("29881", "Arthroscopy knee, with meniscectomy", "surgery", "orthopedic", 500.22, 7.52, 4.83, 1.48),
    ("27446", "Revision total knee arthroplasty", "surgery", "orthopedic", 1755.30, 26.40, 16.97, 5.24),
    ("23472", "Total shoulder arthroplasty", "surgery", "orthopedic", 1488.65, 22.39, 14.39, 4.44),
    ("28296", "Bunionectomy with osteotomy", "surgery", "orthopedic", 689.45, 10.37, 6.66, 2.06),

    # Surgery - General
    ("47562", "Laparoscopic cholecystectomy", "surgery", "general", 681.92, 10.26, 6.59, 2.03),
    ("49505", "Inguinal hernia repair", "surgery", "general", 543.15, 8.17, 5.25, 1.62),
    ("43239", "Upper GI endoscopy with biopsy", "surgery", "general", 268.74, 4.04, 2.60, 0.80),
    ("43249", "Upper GI endoscopy with dilation", "surgery", "general", 315.89, 4.75, 3.05, 0.94),
    ("44970", "Laparoscopic appendectomy", "surgery", "general", 608.33, 9.15, 5.88, 1.81),

    # Surgery - Cardiac
    ("33533", "CABG, single arterial graft", "surgery", "cardiac", 2847.55, 42.82, 27.53, 8.49),
    ("33534", "CABG, two arterial grafts", "surgery", "cardiac", 3156.20, 47.46, 30.51, 9.42),
    ("92928", "Percutaneous coronary stent placement", "surgery", "cardiac", 987.65, 14.85, 9.55, 2.95),
    ("33249", "ICD implantation", "surgery", "cardiac", 1245.80, 18.74, 12.04, 3.72),

    # Radiology
    ("71046", "Chest X-ray, 2 views", "radiology", "diagnostic", 30.84, 0.27, 0.54, 0.03),
    ("71250", "CT chest without contrast", "radiology", "diagnostic", 196.52, 1.28, 4.01, 0.12),
    ("71260", "CT chest with contrast", "radiology", "diagnostic", 240.18, 1.56, 4.90, 0.15),
    ("72148", "MRI lumbar spine without contrast", "radiology", "diagnostic", 310.45, 1.52, 6.57, 0.13),
    ("72141", "MRI cervical spine without contrast", "radiology", "diagnostic", 305.12, 1.49, 6.46, 0.12),
    ("73721", "MRI lower extremity joint without contrast", "radiology", "diagnostic", 289.78, 1.42, 6.13, 0.12),
    ("74177", "CT abdomen/pelvis with contrast", "radiology", "diagnostic", 274.33, 1.78, 5.60, 0.17),
    ("77067", "Screening mammography, bilateral", "radiology", "screening", 142.86, 0.93, 2.92, 0.09),
    ("70553", "MRI brain with and without contrast", "radiology", "diagnostic", 432.15, 2.11, 9.15, 0.18),
    ("76700", "Ultrasound, abdominal, complete", "radiology", "diagnostic", 116.74, 0.76, 2.38, 0.07),

    # Pathology & Lab
    ("80053", "Comprehensive metabolic panel", "pathology", "lab", 14.49, 0.00, 0.38, 0.01),
    ("85025", "Complete blood count with differential", "pathology", "lab", 10.59, 0.00, 0.28, 0.01),
    ("80048", "Basic metabolic panel", "pathology", "lab", 11.73, 0.00, 0.31, 0.01),
    ("83036", "Hemoglobin A1C", "pathology", "lab", 13.82, 0.00, 0.36, 0.01),
    ("82947", "Glucose, quantitative", "pathology", "lab", 7.14, 0.00, 0.19, 0.01),
    ("84443", "TSH (thyroid stimulating hormone)", "pathology", "lab", 22.87, 0.00, 0.60, 0.02),
    ("80061", "Lipid panel", "pathology", "lab", 18.41, 0.00, 0.48, 0.01),
    ("81001", "Urinalysis with microscopy", "pathology", "lab", 4.51, 0.00, 0.12, 0.00),
    ("87086", "Urine culture", "pathology", "lab", 10.31, 0.00, 0.27, 0.01),
    ("88305", "Surgical pathology, gross and microscopic", "pathology", "lab", 73.48, 0.75, 1.57, 0.06),

    # Medicine - Psychiatry
    ("90834", "Psychotherapy, 45 minutes", "medicine", "psychiatry", 102.14, 1.94, 1.32, 0.08),
    ("90837", "Psychotherapy, 60 minutes", "medicine", "psychiatry", 135.72, 2.57, 1.75, 0.11),
    ("90846", "Family psychotherapy without patient", "medicine", "psychiatry", 110.85, 2.10, 1.43, 0.09),

    # Medicine - Injections & Infusions
    ("96372", "Therapeutic injection, SC or IM", "medicine", "injection", 25.46, 0.37, 0.30, 0.02),
    ("96413", "Chemo infusion, first hour", "medicine", "infusion", 152.33, 1.48, 2.81, 0.23),
    ("96365", "IV infusion therapy, first hour", "medicine", "infusion", 108.92, 1.06, 2.01, 0.16),

    # Medicine - Cardiology
    ("93000", "Electrocardiogram (ECG), complete", "medicine", "cardiology", 17.28, 0.22, 0.14, 0.02),
    ("93306", "Echocardiography, complete", "medicine", "cardiology", 215.47, 1.05, 4.56, 0.09),
    ("93452", "Left heart catheterization", "medicine", "cardiology", 537.82, 5.23, 9.94, 1.07),

    # Medicine - Other
    ("92014", "Ophthalmological exam, established patient", "medicine", "ophthalmology", 99.15, 1.88, 1.28, 0.08),
    ("90460", "Immunization administration", "medicine", "preventive", 30.21, 0.57, 0.39, 0.03),
    ("97110", "Therapeutic exercises", "medicine", "physical_therapy", 36.88, 0.70, 0.47, 0.03),
    ("97140", "Manual therapy techniques", "medicine", "physical_therapy", 33.42, 0.63, 0.43, 0.03),
    ("97530", "Therapeutic activities", "medicine", "physical_therapy", 38.15, 0.72, 0.49, 0.03),
]

PAYERS = [
    ("AETNA", "Aetna", "commercial", 1.15, 28000, "national"),
    ("UHC", "UnitedHealthcare", "commercial", 1.08, 42000, "national"),
    ("CIGNA", "Cigna", "commercial", 1.12, 22000, "national"),
    ("BCBS", "Blue Cross Blue Shield", "commercial", 1.20, 35000, "national"),
    ("HUMANA", "Humana", "commercial", 1.05, 18000, "national"),
    ("MEDICARE", "Medicare", "government", 1.00, 63000, "national"),
    ("MEDICAID", "Medicaid", "government", 0.72, 50000, "national"),
]

DIAGNOSIS_CODES = {
    "E11.9": "Type 2 diabetes, unspecified",
    "E11.65": "Type 2 diabetes with hyperglycemia",
    "I10": "Essential hypertension",
    "I25.10": "Atherosclerotic heart disease",
    "I50.9": "Heart failure, unspecified",
    "J44.1": "COPD with acute exacerbation",
    "J06.9": "Acute upper respiratory infection",
    "M54.5": "Low back pain",
    "M17.11": "Primary osteoarthritis, right knee",
    "N18.3": "Chronic kidney disease, stage 3",
    "G47.33": "Obstructive sleep apnea",
    "K21.0": "GERD with esophagitis",
    "F32.1": "Major depressive disorder, moderate",
    "F41.1": "Generalized anxiety disorder",
    "Z00.00": "General adult medical exam",
    "C50.911": "Malignant neoplasm of breast",
    "G43.909": "Migraine, unspecified",
    "S82.001A": "Fracture of tibia, initial encounter",
    "Z23": "Encounter for immunization",
    "R10.9": "Unspecified abdominal pain",
}

# Real CARC (Claim Adjustment Reason Codes) used in 835 remittances
DENIAL_REASONS = [
    ("CO-4", "The procedure code is inconsistent with the modifier used", "coding"),
    ("CO-11", "Diagnosis is inconsistent with the procedure", "coding"),
    ("CO-16", "Claim lacks information or has submission errors", "documentation"),
    ("CO-18", "Exact duplicate claim", "duplicate"),
    ("CO-22", "Care may be covered by another payer per coordination of benefits", "cob"),
    ("CO-27", "Expenses incurred after coverage terminated", "eligibility"),
    ("CO-29", "The time limit for filing has expired", "timely_filing"),
    ("CO-45", "Charge exceeds fee schedule/maximum allowable", "pricing"),
    ("CO-50", "Non-covered service because not deemed medically necessary", "medical_necessity"),
    ("CO-96", "Non-covered charge", "non_covered"),
    ("CO-97", "Payment adjusted because the benefit for this service is in the allowance for another service", "bundling"),
    ("CO-197", "Precertification/authorization/notification absent", "prior_auth"),
    ("CO-204", "This service is not covered when performed in this place of service", "place_of_service"),
    ("OA-23", "Payment adjusted due to coordination of benefits with another plan", "cob"),
    ("PR-1", "Deductible amount", "member_responsibility"),
    ("PR-2", "Coinsurance amount", "member_responsibility"),
    ("PR-3", "Co-payment amount", "member_responsibility"),
]

PROVIDER_SPECIALTIES = [
    "internal_medicine", "family_practice", "cardiology", "orthopedics",
    "gastroenterology", "dermatology", "psychiatry", "neurology",
    "oncology", "pulmonology", "endocrinology", "nephrology",
    "general_surgery", "emergency_medicine", "radiology", "pathology",
    "physical_therapy", "ophthalmology", "anesthesiology", "urology",
]

PLACES_OF_SERVICE = ["11", "21", "22", "23", "24", "31", "81"]


def seed_cpt_codes(conn):
    conn.executemany(
        """INSERT OR REPLACE INTO cpt_codes
           (code, description, category, subcategory, medicare_rate,
            avg_commercial_rate, rvu_work, rvu_practice, rvu_malpractice)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(code, desc, cat, subcat, rate, round(rate * 1.12, 2), rvu_w, rvu_p, rvu_m)
         for code, desc, cat, subcat, rate, rvu_w, rvu_p, rvu_m in CPT_CODES],
    )


def seed_payers(conn):
    conn.executemany(
        """INSERT OR REPLACE INTO payers
           (payer_id, payer_name, payer_type, fee_schedule_multiplier,
            network_size, region)
           VALUES (?, ?, ?, ?, ?, ?)""",
        PAYERS,
    )


def seed_payer_rates(conn):
    rng = np.random.default_rng(RANDOM_SEED)
    rows = []
    for payer_id, _, _, multiplier, _, _ in PAYERS:
        for code, _, _, _, medicare_rate, _, _, _ in CPT_CODES:
            # Each payer has a base multiplier with per-code noise
            noise = rng.normal(1.0, 0.08)
            rate = round(medicare_rate * multiplier * noise, 2)
            rate = max(rate, 1.00)
            rows.append((payer_id, code, rate, "2024-01-01", "2024-12-31", "fee_schedule"))

    conn.executemany(
        """INSERT OR REPLACE INTO payer_rates
           (payer_id, cpt_code, contracted_rate, effective_date,
            expiration_date, rate_type)
           VALUES (?, ?, ?, ?, ?, ?)""",
        rows,
    )


def seed_claims(conn, n_claims=10000):
    rng = np.random.default_rng(RANDOM_SEED)
    random.seed(RANDOM_SEED)

    cpt_list = [c[0] for c in CPT_CODES]
    cpt_rates = {c[0]: c[4] for c in CPT_CODES}
    cpt_categories = {c[0]: c[2] for c in CPT_CODES}
    dx_codes = list(DIAGNOSIS_CODES.keys())
    payer_ids = [p[0] for p in PAYERS]
    payer_weights = [0.20, 0.25, 0.15, 0.22, 0.08, 0.07, 0.03]

    # Pre-fetch payer rates for billed amount calibration
    cursor = conn.execute("SELECT payer_id, cpt_code, contracted_rate FROM payer_rates")
    payer_rate_lookup = {}
    for row in cursor:
        payer_rate_lookup[(row[0], row[1])] = row[2]

    base_date = datetime(2024, 1, 1)
    claim_rows = []
    denial_rows = []

    for i in range(n_claims):
        claim_id = f"CLM-2024-{i:06d}"

        payer_id = rng.choice(payer_ids, p=payer_weights)
        cpt_code = rng.choice(cpt_list)
        dx_code = rng.choice(dx_codes)
        provider_npi = f"{rng.integers(1000000000, 9999999999)}"
        member_id = f"MBR-{rng.integers(1, 10000):06d}"
        specialty = rng.choice(PROVIDER_SPECIALTIES)

        service_date = base_date + timedelta(days=int(rng.integers(0, 365)))
        submission_lag = int(rng.exponential(scale=12)) + 1
        submission_date = service_date + timedelta(days=submission_lag)

        pos = rng.choice(PLACES_OF_SERVICE, p=[0.45, 0.08, 0.15, 0.07, 0.05, 0.03, 0.17])

        medicare_rate = cpt_rates[cpt_code]
        contracted = payer_rate_lookup.get((payer_id, cpt_code), medicare_rate)

        # Billed amount is typically 1.5-4x the contracted rate
        billed_multiplier = rng.uniform(1.5, 4.0)
        billed_amount = round(contracted * billed_multiplier, 2)
        allowed_amount = round(contracted * rng.uniform(0.95, 1.05), 2)

        # Denial probability
        denial_prob = 0.08
        if submission_lag > 90:
            denial_prob += 0.40
        elif submission_lag > 60:
            denial_prob += 0.15
        if billed_amount > 5000:
            denial_prob += 0.10
        if cpt_categories[cpt_code] == "surgery":
            denial_prob += 0.08
        if pos == "21":
            denial_prob += 0.06
        if payer_id == "MEDICAID":
            denial_prob += 0.05

        denial_prob = min(denial_prob, 0.85)
        is_denied = rng.random() < denial_prob

        if is_denied:
            status = "denied"
            paid_amount = 0.0
            member_liability = 0.0
        else:
            status = rng.choice(["paid", "partial_paid"], p=[0.85, 0.15])
            if status == "paid":
                paid_amount = round(allowed_amount * rng.uniform(0.85, 1.0), 2)
                member_liability = round(allowed_amount - paid_amount, 2)
            else:
                paid_amount = round(allowed_amount * rng.uniform(0.50, 0.80), 2)
                member_liability = round(allowed_amount - paid_amount, 2)

        adj_days = rng.integers(3, 45)
        adjudication_date = submission_date + timedelta(days=int(adj_days))

        claim_rows.append((
            claim_id, member_id, provider_npi, payer_id, cpt_code,
            dx_code, pos, service_date.strftime("%Y-%m-%d"),
            submission_date.strftime("%Y-%m-%d"), billed_amount,
            allowed_amount, paid_amount, member_liability, status,
            adjudication_date.strftime("%Y-%m-%d"), specialty,
        ))

        if is_denied:
            # Pick 1-2 denial reasons weighted by category
            if submission_lag > 90:
                reason = DENIAL_REASONS[6]  # CO-29 timely filing
            elif cpt_categories[cpt_code] == "surgery" and rng.random() < 0.5:
                reason = DENIAL_REASONS[11]  # CO-197 prior auth
            elif billed_amount > 5000:
                reason = DENIAL_REASONS[7]  # CO-45 exceeds fee schedule
            else:
                reason = rng.choice(DENIAL_REASONS)

            denial_rows.append((
                claim_id, reason[0], reason[1], reason[2],
            ))

            # 30% chance of a secondary denial reason
            if rng.random() < 0.3:
                secondary = rng.choice(DENIAL_REASONS)
                if secondary[0] != reason[0]:
                    denial_rows.append((
                        claim_id, secondary[0], secondary[1], secondary[2],
                    ))

    conn.executemany(
        """INSERT OR REPLACE INTO claims
           (claim_id, member_id, provider_npi, payer_id, cpt_code,
            diagnosis_code, place_of_service, service_date, submission_date,
            billed_amount, allowed_amount, paid_amount, member_liability,
            status, adjudication_date, provider_specialty)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        claim_rows,
    )

    conn.executemany(
        """INSERT OR REPLACE INTO denial_reasons
           (claim_id, reason_code, reason_description, category)
           VALUES (?, ?, ?, ?)""",
        denial_rows,
    )


def seed_all():
    conn = get_connection()
    init_schema(conn)

    print("Seeding CPT codes...")
    seed_cpt_codes(conn)

    print("Seeding payers...")
    seed_payers(conn)

    print("Seeding payer rates...")
    seed_payer_rates(conn)

    print("Seeding claims...")
    seed_claims(conn)

    conn.commit()

    # Quick stats
    total_claims = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
    denied = conn.execute("SELECT COUNT(*) FROM claims WHERE status='denied'").fetchone()[0]
    total_cpt = conn.execute("SELECT COUNT(*) FROM cpt_codes").fetchone()[0]
    total_payers = conn.execute("SELECT COUNT(*) FROM payers").fetchone()[0]

    print(f"\nDatabase seeded:")
    print(f"  CPT codes:  {total_cpt}")
    print(f"  Payers:     {total_payers}")
    print(f"  Claims:     {total_claims:,}")
    print(f"  Denied:     {denied:,} ({denied/total_claims:.1%})")
    print(f"  Denial reasons: {conn.execute('SELECT COUNT(*) FROM denial_reasons').fetchone()[0]:,}")

    conn.close()


if __name__ == "__main__":
    seed_all()
