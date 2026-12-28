"""Warning lifecycle tests, using only synthetic messages."""
import unittest
from datetime import datetime, timezone
from test_independent_v1 import warning_v1 as v1

NOW = datetime(2027, 1, 1, 1, tzinfo=timezone.utc).timestamp()

def warning(mid, action="alert", targets=(), expiry="2027-01-01T10:00+08:00"):
    return {
        "id": mid, "senderName": "测试气象台",
        "messageType": {"code": action, "supersedes": list(targets)},
        "eventType": {"code": "1006", "name": "大风"},
        "issuedTime": "2027-01-01T08:00+08:00",
        "effectiveTime": "2027-01-01T08:05+08:00",
        "onsetTime": "2027-01-01T10:30+08:00", "expireTime": expiry,
        "severity": "moderate", "urgency": None, "certainty": "likely",
        "icon": "1006", "color": {"code": "yellow", "red": 200, "green": 150, "blue": 20, "alpha": 1},
        "headline": "测试预警", "description": "测试正文", "criteria": "测试标准",
        "instruction": "测试防御指南", "responseTypes": ["prepare"]
    }

def payload(*rows):
    return {"metadata":{"tag":"fixture", "zeroResult":not rows, "attributions":["fixture source"]}, "alerts":list(rows)}

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.snap=v1.WarningSnapshot()
        self.snap.set_location("39.92/116.41")

    def view(self, now=NOW, failed=False):
        return self.snap.attributes(now, 10, True, failed)

    def test_active_fields(self):
        self.assertEqual(self.snap.accept(payload(warning("a")),NOW),[])
        view=self.view()
        self.assertEqual(view["warning_status"],"active")
        self.assertEqual(view["warning_count"],1)
        w=view["warning"][0]
        self.assertEqual(w["id"],"a")
        self.assertEqual(w["level"],"黄色")
        self.assertEqual(w["criteria"],"测试标准")
        self.assertEqual(w["instruction"],"测试防御指南")
        self.assertEqual(w["onsetTime"],"2027-01-01T10:30+08:00")
        self.assertIsNone(w["urgency"])
        self.assertEqual(w["color"]["red"],200)
        self.assertEqual(view["warning_attributions"],["fixture source"])

    def test_update_cancel_and_no_replay(self):
        self.snap.accept(payload(warning("a")),NOW)
        updates=self.snap.accept(payload(warning("b","update",["a"]),warning("a")),NOW+10)
        self.assertEqual([w["id"] for w in updates],["b"])
        self.assertEqual([w["id"] for w in self.view()["warning"]],["b"])
        self.assertEqual(self.snap.accept(payload(warning("b","update",["a"])),NOW+20),[])
        cancels=self.snap.accept(payload(warning("b","update",["a"]),warning("c","cancel",["b"])),NOW+30)
        self.assertEqual([w["id"] for w in cancels],["c"])
        self.assertEqual(self.view()["warning_status"],"clear")
        self.assertEqual(self.view()["warning_count"],0)
        self.assertEqual(self.view()["warning_cancellations"][0]["id"],"c")
        self.assertEqual(self.snap.accept(payload(),NOW+40),[])
        self.assertEqual(self.view()["warning_cancellations"],[])

    def test_failed_and_elapsed_not_clear(self):
        self.assertEqual(self.view()["warning_status"],"unknown")
        self.snap.accept(payload(),NOW)
        self.assertEqual(self.view()["warning_status"],"clear")
        self.assertEqual(self.view(failed=True)["warning_status"],"stale")
        self.assertIsNone(self.view(failed=True)["warning_count"])
        self.assertEqual(self.view(NOW+691)["warning_status"],"stale")

    def test_expired_warn_not_cancelled(self):
        self.snap.accept(payload(warning("a")),NOW)
        view=self.view(NOW+3600)
        self.assertEqual(view["warning"],[])
        self.assertEqual(view["warning_cancellations"],[])
        self.assertEqual(view["warning_status"],"stale")
        self.assertIsNone(view["warning_count"])

    def test_malformed_does_not_replace_snapshot(self):
        self.snap.accept(payload(warning("a")),NOW)
        for bad in ({"alerts":[{}]},payload({**warning("b"), "expireTime":"oops"}),
                    {"metadata":{"zeroResult":True},"alerts":[warning("b")]},
                    payload(warning("b","unsupported")), payload(warning("b","update",["c"]),warning("c","update",["b"]))):
            with self.assertRaises(ValueError):
                self.snap.accept(bad,NOW+5)
        self.assertEqual(self.view()["warning"][0]["id"],"a")

    def test_location_change_clears_previous_location(self):
        self.snap.accept(payload(warning("a")),NOW)
        self.assertFalse(self.snap.set_location("39.92/116.41"))
        self.assertTrue(self.snap.set_location("39.93/116.41"))
        self.assertEqual(self.view()["warning"],[])
        self.assertEqual(self.view()["warning_status"],"unknown")
        self.assertEqual(self.snap.accept(payload(warning("new")),NOW+5),[])

    def test_explicit_zero_and_disabled(self):
        self.snap.accept({"metadata":{"zeroResult":True}},NOW)
        self.assertEqual(self.view()["warning_status"],"clear")
        self.assertEqual(self.snap.attributes(NOW, 10, False)["warning_status"],"disabled")
