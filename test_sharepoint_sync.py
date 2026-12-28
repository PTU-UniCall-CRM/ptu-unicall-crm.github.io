import tempfile
from datetime import datetime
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
        self.assertEqual((rec["know_us"], rec["comment"], rec["stage"]), ("Admission list", "Heard about us: From my father", "New Application"))

    def test_new_rows_go_to_admissions_and_keep_the_answer(self):
        rec = sp.build_record({"name": "Ali", "phone number": "998901110009", "id": "ID 9", "know us": "Instagram"})
        self.assertEqual((rec["workflow_owner"], rec["admission_status"], rec["know_us"]), ("admissions", "In review", "Admission list"))
        self.assertEqual((rec["custom_fields"], rec["workflow_tasks"][0]["to_team"]), ({"admission_list_id": "ID 9", "heard_from": "Instagram", "heard_group": "Instagram"}, "admissions"))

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
        self.assertEqual(log[0]["problems"], [{"sheet": "Sheet1", "row": 4, "reason": "phone_in_use"}, {"sheet": "Sheet1", "row": 5, "reason": "no_phone"}, {"sheet": "Sheet1", "row": 6, "reason": "duplicate_id"}])
        self.assertEqual(posted[0]["applicant_id"], "ID 2")
        self.assertEqual(path.read_bytes(), before)

    def test_sheet2_written_after_backup(self):
        path = make_book([["1", "30/11/2026", "Ali", "A", "998901110001", "X", "ID 1", "-", ""]])
        found = [{"applicant_id": "ID 1", "stage": "Contacted", "operator_name": "Aziza", "priority": "High", "callback_date": None, "last_contact_at": None, "know_us": "Admission list"}]
        with mock.patch.object(sp, "rest", lambda *a, **k: found):
            n = sp.write_sheet2({}, path, sp.read_rows(path, "Sheet1"), "Sheet2")
        self.assertEqual(n, 1)
        book = openpyxl.load_workbook(path)
        self.assertEqual(book["Sheet2"]["B2"].value, "Contacted")
        self.assertEqual(book["Sheet1"]["C2"].value, "Ali")
        self.assertTrue(path.with_suffix(".xlsx.bak").exists())

    def test_status_comes_from_contract_and_comment(self):
        stage = lambda **kw: sp.map_status(kw)["stage"]
        self.assertEqual(stage(contract="Paid "), "Admitted")
        self.assertEqual((stage(contract="paid 2 year"), stage(contract="Signed "), stage(contract="sent"), stage(contract="waiting")), ("Admitted", "Contract Sent", "Contract Sent", "Contract Sent"))
        self.assertEqual((stage(contract="inner exam19-may"), stage(reply="Inner exam 7 july")), ("Exam/Interview", "Exam/Interview"))
        self.assertEqual((stage(contract="not pass"), stage(contract="sent", comment="reject.chose another university")), ("Rejected", "Rejected"))
        self.assertEqual((stage(contract="", comment="-"), stage()), ("New Application", "New Application"))
        rec = sp.build_record({"name": "A", "phone number": "998901110001", "id": "ID 1", "contract": "sent", "comment": "reject. chose another university"})
        self.assertEqual((rec["workflow_owner"], rec["custom_fields"]["_lost"], rec["admission_notes"]), ("completed", "other_university", "[Rejection] chose another university"))
        self.assertEqual(rec["workflow_tasks"], [])

    def test_unclear_contract_text_is_held_back_and_reasons_are_grouped(self):
        for text in ("refund", "paid (need to refund)", "grant", "inner pass", "cefr retake in june", "2026-08-04 00:00:00"):
            self.assertTrue(sp.map_status({"contract": text}).get("review"), text)
        self.assertEqual(sp.map_status({"contract": "paid (reject)"})["stage"], "Rejected")
        self.assertEqual([sp.lost_reason(t) for t in ("wants only grant", "dtm good score", "study abroad", "9-grade", "he is getting married")],
                         ["fee", "other_university", "other_university", "not_eligible", "other"])
        self.assertNotIn("lost", sp.map_status({"comment": "reject"}))
        path = make_book([["1", "30/11/2026", "Ali", "A", "998901110001", "X", "ID 1", "-", ""]])
        book = openpyxl.load_workbook(path)
        book.active.cell(1, 10, "Contract")
        book.active.cell(2, 10, "refund")
        book.save(path)
        out = sp.run({"SHAREPOINT_EXCEL_PATH": str(path), "SHAREPOINT_SHEETS": "Sheet1"}, dry=True)
        self.assertEqual((out["created"], out["invalid"], out["problems"]), (0, 1, {"contract_review": 1}))

    def test_rejected_sheet_with_shifted_columns(self):
        path = make_book([])
        book = openpyxl.load_workbook(path)
        sheet = book.create_sheet("Rejected")
        sheet.append(["N", "Phone number", "ID", "Home number", "Postal code", "Conditional offer", "Comment", "Столбец1"])
        sheet.append(["1", "998901110001", "ID 1", "3", None, "Maktabdan", "10-grade", None])
        sheet.append(["2", "998901110002", "ID 2", "16", "School visit", "9-grade", None, None])
        sheet.append(["3", "998901110003", "ID 3", "5", "100100", "Friends", "chose another university", None])
        book.save(path)
        rows = sp.read_all(path, ["Rejected"])
        self.assertEqual([(r["know us"], r["comment"], r["postal code"]) for r in rows],
                         [("Maktabdan", "10-grade", ""), ("School visit", "9-grade", ""), ("Friends", "chose another university", "100100")])

    def test_old_intake_rows_are_listed_apart_and_closed_ones_are_not(self):
        base = {"name": "A", "phone number": "998901110001", "id": "ID 1"}
        new = sp.build_record(base, "2026")
        self.assertEqual((new["custom_fields"]["intake"], new["workflow_tasks"], new["stage"]), ("2026", [], "New Application"))
        sent = sp.build_record({**base, "contract": "sent"}, "2026")
        self.assertEqual((sent["custom_fields"]["intake"], sent["stage"]), ("2026", "Contract Sent"))
        for closed in ({"contract": "paid"}, {"comment": "reject"}):
            self.assertNotIn("intake", sp.build_record({**base, **closed}, "2026")["custom_fields"])
        self.assertNotIn("intake", sp.build_record(base)["custom_fields"])  # no label, no list: the live sync is unchanged
        self.assertEqual(len(sp.build_record(base)["workflow_tasks"]), 1)

    def test_dates_and_junk(self):
        self.assertEqual((sp.iso_date("4/13/2026"), sp.iso_date("30/11/2026"), sp.iso_date(39617), sp.iso_date("soon")), ("2026-04-13", "2026-11-30", "2008-06-18", ""))
        self.assertEqual(sp.iso_date(None, today=False), "")
        rec = sp.build_record({"phone number": "998901110001", "id": "ID 1", "postal code": "0", "home number": "-1", "date of birth": datetime(2009, 9, 7)})
        self.assertEqual((rec["postal_code"], rec["home_number"], rec["date_of_birth"]), ("", "", "2009-09-07"))

    def test_dry_run_reads_every_sheet_and_touches_nothing(self):
        path = make_book([["1", "30/11/2026", "Ali", "A", "998901110001", "X", "ID 1", "-", ""]])
        book = openpyxl.load_workbook(path)
        rejected = book.create_sheet("Rejected")
        rejected.append(["N", "Application date", "Name", "Phone number", "ID", "Conditional offer", "Comment"])
        rejected.append(["1", "30/11/2026", "Vali", "998901110002", "ID 2", "Friends", "9-grade"])
        rejected.append(["2", "30/11/2026", "Same", "998901110001", "ID 1", "", ""])
        book.save(path)
        with mock.patch.object(sp, "rest", side_effect=AssertionError("no database in a dry run")):
            out = sp.run({"SHAREPOINT_EXCEL_PATH": str(path), "SHAREPOINT_SHEETS": "Sheet1,Rejected"}, dry=True)
        self.assertEqual((out["rows"], out["created"], out["stages"], out["problems"]), (3, 2, {"New Application": 1, "Rejected": 1}, {"duplicate_id": 1, "rejected_sheet_conflict": 1}))

    def test_call_center_sheet_creates_updates_and_never_overwrites_other_leads(self):
        head = "Full name ,Contact number,Lead Source,Status Tracking,Communication Date,Next Follow-up Date,School"
        text = head + "\nAli,33 404 07 57,Instagram,New lead,24.11.2026,,S1\nVali,90 111 00 02,Friends,Callback,30.11.2026,05.12.2026,\nBad,12,x,,,,\nSame,90 111 00 03,x,New lead,,,\nSame2,90 111 00 03,x,New lead,,,\n"
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = text.encode()
        with mock.patch.object(sp.urllib.request, "urlopen", return_value=resp):
            rows = sp.read_callsheet({"CALLSHEET_ID": "abc"})
        self.assertEqual(len(rows), 5)
        a = sp.build_call_record(rows[0])
        self.assertEqual((a["applicant_id"], a["stage"], a["know_us"], a["callback_date"], a["application_date"]), ("CC-998334040757", "New Application", "Instagram", None, "2026-11-24"))
        self.assertIsNone(sp.build_call_record(rows[2]))
        b = sp.build_call_record(rows[1])
        self.assertEqual((b["stage"], b["callback_date"]), ("Callback Scheduled", "2026-12-05T09:00:00+05:00"))
        # UniCall already has: row 1 unchanged, row 2 from the sheet but edited, row 4 phone owned by the admission list
        unchanged = {"id": "u1", "applicant_id": a["applicant_id"], "custom_fields": {"sheet_hash": a["custom_fields"]["sheet_hash"]}}
        prev = {**b["custom_fields"]["sheet_prev"], "comment": "old note", "know_us": "Friends"}  # the sheet's comment changed since the last run
        edited = {"id": "u2", "applicant_id": b["applicant_id"], "stage": "Contacted", "know_us": "Campus Tour", "operator_name": "Staff edit",
                  "custom_fields": {"sheet_hash": "old", "sheet_status": "Callback", "x": 1, "sheet_prev": prev}}
        other = {"id": "u3", "applicant_id": "ID 9"}
        writes = []

        def fake_rest(env, query, method="GET", body=None, prefer=""):
            if method == "GET":
                self.assertIn("know_us", query)  # the history entry needs the source UniCall has now
                return [unchanged | {"normalized_phone": "998334040757", "archived": False}, edited | {"normalized_phone": "998901110002", "archived": False},
                        other | {"normalized_phone": "998901110003", "archived": False}] if "offset=0" in query else []
            writes.append((method, query, body))
        with mock.patch.object(sp, "rest", fake_rest), mock.patch.object(sp, "read_callsheet", return_value=rows):
            out = sp.run_callsheet({})
        self.assertEqual(out, {"rows": 5, "created": 0, "updated": 1, "unchanged": 1, "skipped": 2, "invalid": 1})
        method, query, patch = writes[0]
        self.assertEqual((method, query, len(writes)), ("PATCH", "applicants?id=eq.u2", 1))
        self.assertEqual(patch["custom_fields"]["x"], 1)  # other custom fields survive
        self.assertNotIn("stage", patch)  # the sheet's status did not change, so UniCall's stage stays
        self.assertNotIn("know_us", patch)  # source set in UniCall survives: the sheet did not change it
        self.assertNotIn("operator_name", patch)
        # a source change made in the sheet is applied and kept in the history
        row = {**rows[1], "lead source": "Instagram"}
        b2 = sp.build_call_record(row)
        edited["custom_fields"]["sheet_hash"] = "other"
        writes.clear()
        with mock.patch.object(sp, "rest", fake_rest), mock.patch.object(sp, "read_callsheet", return_value=[row]):
            sp.run_callsheet({})
        patch = writes[0][2]
        self.assertEqual(patch["know_us"], "Instagram")
        self.assertEqual(patch["custom_fields"]["source_changes"][-1]["to"], "Instagram")
        self.assertEqual(patch["custom_fields"]["source_changes"][-1]["from"], "Campus Tour")
        self.assertEqual(b2["know_us"], "Instagram")

    def test_unshared_sheet_fails_loudly_and_manual_sync_is_seen(self):
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b"<!DOCTYPE html><html>sign in"
        with mock.patch.object(sp.urllib.request, "urlopen", return_value=resp):
            with self.assertRaisesRegex(ValueError, "not shared"):
                sp.read_callsheet({"CALLSHEET_URL": "https://x"})
        with mock.patch.object(sp, "rest", return_value=[{"requested_at": "2026-12-28T03:01:00+00:00"}]):
            self.assertEqual(sp.sync_request({}), "2026-12-28T03:01:00+00:00")
        with mock.patch.object(sp, "rest", return_value=[{"requested_at": None}]):
            self.assertEqual(sp.sync_request({}), "")

    def test_offline_database_does_not_stop_the_watch_loop(self):
        with mock.patch.object(sp, "rest", side_effect=sp.urllib.error.URLError("offline")):
            self.assertIsNone(sp.sync_request({}))
        with mock.patch.object(sp, "rest", side_effect=sp.urllib.error.HTTPError("u", 404, "x", {}, None)):
            self.assertEqual(sp.sync_request({}), "")  # migration 011 missing: same as never pressed
        calls = []

        def fake_sleep(_):
            calls.append(1)
            if len(calls) == 3:
                raise KeyboardInterrupt
        with mock.patch.object(sp, "rest", side_effect=sp.urllib.error.URLError("offline")), mock.patch.object(sp, "sync_once", return_value={}), \
                mock.patch.object(sp.time, "sleep", fake_sleep):
            with self.assertRaises(KeyboardInterrupt):
                sp.loop({}, True)  # the status write and the press check fail offline; the loop goes on to the next pass
        self.assertEqual(len(calls), 3)

    def test_wrong_sheet_name_fails_loudly(self):
        with self.assertRaises(ValueError):
            sp.run({"SHAREPOINT_EXCEL_PATH": str(make_book([])), "SHAREPOINT_SHEETS": "Nope"}, dry=True)


if __name__ == "__main__":
    unittest.main()
