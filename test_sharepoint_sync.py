import tempfile
import unittest
from pathlib import Path
from unittest import mock

import openpyxl

import sharepoint_sync as sp

HEADER = ["N", "Application date", "Name", "Last Name", "Phone number", "Faculty type", "ID", "Reply", "Know us"]


def make_book(rows):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sheet1"
    sheet.append(HEADER)
    for row in rows:
        sheet.append(row)
    path = Path(tempfile.mkdtemp()) / "main.xlsx"
    book.save(path)
    return path


class SharepointSync(unittest.TestCase):
    def test_record_mapping(self):
        rec = sp.build_record({"application date": "30/11/2026", "name": "Ali", "phone number": "998509941039", "id": "ID 1", "reply": "-", "know us": "From my father"})
        self.assertEqual((rec["application_date"], rec["normalized_phone"], rec["phone_number"], rec["reply"]), ("2026-11-30", "998509941039", "998509941039", ""))
        self.assertEqual((rec["know_us"], rec["comment"], rec["stage"]), ("Website", "Heard about us: From my father", "New Application"))

    def test_new_rows_go_to_admissions_and_keep_the_answer(self):
        rec = sp.build_record({"name": "Ali", "phone number": "998901110009", "id": "ID 9", "know us": "Instagram"})
        self.assertEqual((rec["workflow_owner"], rec["admission_status"], rec["know_us"]), ("admissions", "In review", "Website"))
        self.assertEqual((rec["custom_fields"], rec["workflow_tasks"][0]["to_team"]), ({"admission_list_id": "ID 9", "heard_from": "Instagram"}, "admissions"))

    def test_lead_from_another_channel_moves_to_admissions_once(self):
        path = make_book([["1", "30/11/2026", "Ali", "A", "998901110001", "X", "ID 1", "-", "Friend"]])
        lead = {"id": "u1", "applicant_id": "ID 270001", "normalized_phone": "998901110001", "workflow_owner": "call_center",
                "admission_status": "Not started", "stage": "Contacted", "archived": False, "know_us": "Instagram", "name": "Alisher",
                "workflow_tasks": [], "workflow_events": []}
        writes = []

        def fake_rest(env, query, method="GET", body=None, prefer=""):
            if query.startswith("import_log"):
                return []
            if method != "GET":
                writes.append((method, body))
                return None
            return [dict(lead)]

        env = {"SHAREPOINT_EXCEL_PATH": str(path), "SUPABASE_URL": "https://x", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with mock.patch.object(sp, "rest", fake_rest):
            out = sp.run(env)
            self.assertEqual((out["created"], out["moved"], len(writes)), (0, 1, 1))
            method, patch = writes[0]
            self.assertEqual((method, patch["workflow_owner"], patch["last_name"]), ("PATCH", "admissions", "A"))
            self.assertNotIn("know_us", patch)
            self.assertNotIn("name", patch)  # already filled in UniCall
            lead.update(workflow_owner="call_center", admission_status="In review")  # returned by Admissions
            self.assertEqual((sp.run(env)["moved"], len(writes)), (0, 1))

    def test_rows_without_phone_or_id_are_skipped(self):
        self.assertIsNone(sp.build_record({"name": "A", "phone number": "12", "id": "ID 2"}))
        self.assertIsNone(sp.build_record({"name": "A", "phone number": "998901112233", "id": ""}))

    def test_run_creates_only_new_rows_and_never_touches_the_file(self):
        path = make_book([["1", "30/11/2026", "Ali", "A", "998901110001", "X", "ID 1", "-", "Friend"],
                          ["2", "30/11/2026", "Vali", "B", "998901110002", "X", "ID 2", "-", ""],
                          ["3", "30/11/2026", "Dup", "C", "998901110003", "X", "ID 3", "-", ""],
                          ["4", "30/11/2026", "NoPhone", "D", "12", "X", "ID 4", "-", ""],
                          ["5", "30/11/2026", "Vali", "B", "998901110002", "X", "ID 2", "-", ""]])
        before = path.read_bytes()
        posted, log = [], []

        def fake_rest(env, query, method="GET", body=None, prefer=""):
            if query.startswith("import_log"):
                return log.append(body) if method == "POST" else log[-1:]
            if method == "POST":
                posted.extend(body)
                return None
            return [{"applicant_id": "ID 1", "normalized_phone": "998901110001"}, {"applicant_id": "OTHER", "normalized_phone": "998901110003"}]

        with mock.patch.object(sp, "rest", fake_rest):
            out = sp.run({"SHAREPOINT_EXCEL_PATH": str(path), "SUPABASE_URL": "https://x", "SUPABASE_SERVICE_ROLE_KEY": "k"})
            sp.write_log({}, path, out, log[-1]["problems"])  # same result again: no second row
        self.assertEqual((out["rows"], out["created"], out["moved"], out["existing"], out["invalid"]), (5, 1, 0, 3, 1))
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["total"], sum(log[0][k] for k in ("created", "moved", "existing", "invalid")))
        self.assertEqual(log[0]["problems"], [{"row": 4, "reason": "phone_in_use"}, {"row": 5, "reason": "no_phone"}, {"row": 6, "reason": "duplicate_id"}])
        self.assertEqual(posted[0]["applicant_id"], "ID 2")
        self.assertEqual(path.read_bytes(), before)

    def test_sheet2_written_after_backup(self):
        path = make_book([["1", "30/11/2026", "Ali", "A", "998901110001", "X", "ID 1", "-", ""]])
        found = [{"applicant_id": "ID 1", "stage": "Contacted", "operator_name": "Aziza", "priority": "High", "callback_date": None, "last_contact_at": None, "know_us": "Website"}]
        with mock.patch.object(sp, "rest", lambda *a, **k: found):
            n = sp.write_sheet2({}, path, sp.read_rows(path, "Sheet1"), "Sheet2")
        self.assertEqual(n, 1)
        book = openpyxl.load_workbook(path)
        self.assertEqual(book["Sheet2"]["B2"].value, "Contacted")
        self.assertEqual(book["Sheet1"]["C2"].value, "Ali")
        self.assertTrue(path.with_suffix(".xlsx.bak").exists())


if __name__ == "__main__":
    unittest.main()
