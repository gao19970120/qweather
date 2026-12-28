"""Regression tests for official QWeather problem types and retry policy."""
import ast
import json
from datetime import datetime, timezone
from email.utils import format_datetime
import unittest
from types import SimpleNamespace
import requests

from test_independent_v1 import ROOT, auth, api_errors

BASE = "https://dev.qweather.com/docs/resource/error-code/#"


def problem(status, slug, **extra):
    return {"error": {"status": status, "type": BASE + slug, **extra}}


class ErrorClassificationTests(unittest.TestCase):
    def test_official_problem_types(self):
        cases = [
            (400, "invalid-parameters", "invalid_request"),
            (400, "missing-parameter", "invalid_request"),
            (400, "no-such-location", "invalid_location"),
            (400, "data-not-available", "data_not_available"),
            (401, "unauthorized", "invalid_auth"),
            (403, "invalid-host", "invalid_host"),
            (403, "no-credit", "no_credit"),
            (403, "overdue", "overdue"),
            (403, "security-restriction", "security_restriction"),
            (403, "account-suspension", "account_suspension"),
            (403, "deprecated", "deprecated"),
            (403, "forbidden", "forbidden"),
            (404, "not-found", "not_found"),
            (405, "method-not-allowed", "invalid_request"),
            (429, "too-many-requests", "rate_limit"),
            (429, "over-monthly-limit", "monthly_limit"),
            (500, "unknown-error", "server_error"),
        ]
        for status, slug, expected in cases:
            with self.subTest(slug=slug):
                self.assertEqual(api_errors.classify_response(status, problem(status,slug)), api_errors.Failure(expected,status))

    def test_invalid_host_title_matches_real_response(self):
        r={"error":{"status":403,"title":"Invalid Host","detail":"An invalid or unauthorized API Host."}}
        self.assertEqual(api_errors.classify_response(403,r).category,"invalid_host")

    def test_fallback_and_legacy_codes(self):
        for http, body, expected in [
            (401,None,"invalid_auth"),(403,None,"forbidden"),(429,"html","rate_limit"),
            (502,None,"server_error"),(302,None,"invalid_response"),
            (200,{"code":"401"},"invalid_auth"),(200,{"code":"204"},"data_not_available"),
            (200,{"code":"429"},"rate_limit"),(200,{"code":"secret"},"invalid_response"),
            (200,problem(403,"invalid-host"),"invalid_host"),
        ]:
            with self.subTest(http=http,body=body):
                self.assertEqual(api_errors.classify_response(http,body).category,expected)
        self.assertIsNone(api_errors.classify_response(200,{"code":"200"}))
        self.assertIsNone(api_errors.classify_response(200,{"validTime":"today"}))

    def test_arbitrary_error_text_not_copied_or_classified_as_host(self):
        body={"error":{"status":403,"type":"https://untrusted.example/#invalid-host","title":"SECRET-123","detail":"invalid host private SECRET-123"}}
        error=api_errors.classify_response(403,body)
        self.assertEqual(error.category,"forbidden")
        self.assertNotIn("SECRET",repr(error))
        self.assertEqual(api_errors.classify_response(401,problem(403,"invalid-host")).category,"invalid_auth")

    def test_optional_payloads_distinguish_empty_from_malformed(self):
        self.assertTrue(api_errors.validate_payload("_warning_data",{"metadata":{"zeroResult":True}}))
        self.assertTrue(api_errors.validate_payload("_warning_data",{"alerts":[]}))
        self.assertFalse(api_errors.validate_payload("_warning_data",{"bad":1}))
        self.assertFalse(api_errors.validate_payload("_warning_data",{"alerts":[42]}))
        self.assertTrue(api_errors.validate_payload("_minutely_data",{"minutely":[]}))
        self.assertFalse(api_errors.validate_payload("_minutely_data",{"missing":1}))
        self.assertFalse(api_errors.validate_payload("_geo_data",{"location":[]}))
        self.assertTrue(api_errors.validate_payload("_air_data",{"indexes":[],"pollutants":[]}))
        self.assertFalse(api_errors.validate_payload("_air_indices",{"code":"200"}))

    def test_translation_coverage(self):
        cats={category for _,category in api_errors._PROBLEMS.values()} | set(api_errors._STATUS.values()) | {"timeout","communication","invalid_response"}
        for lang in ["en","zh-Hans"]:
            obj=json.loads((ROOT/"translations"/(lang+".json")).read_text(encoding="utf8"))
            for kind in ["config","options"]:
                self.assertFalse(cats-set(obj[kind]["error"]))


class BackoffTests(unittest.TestCase):
    def test_global_error_blocks_even_other_routes_and_inflight_success(self):
        r=api_errors.RetryState()
        failure=api_errors.Failure("invalid_host",403)
        r.fail("now",failure,1000)
        r.fail("daily",failure,1000)
        self.assertEqual(r.snapshot()["global"]["count"],1)
        r.success("hourly",1000)
        self.assertFalse(r.allowed("hourly",1001))
        self.assertFalse(r.allowed("now",1001))
        self.assertTrue(r.allowed("now",8200))
        r.success("now",8200)
        r.success("daily",8200)
        self.assertEqual(r.snapshot(),{})

    def test_per_route_permission_and_transient_isolation(self):
        r=api_errors.RetryState()
        r.fail("alerts",api_errors.Failure("forbidden",403),10)
        self.assertFalse(r.allowed("alerts",11))
        self.assertTrue(r.allowed("now",11))
        r.fail("daily",api_errors.Failure("server_error",503),10)
        self.assertFalse(r.allowed("daily",69))
        self.assertTrue(r.allowed("daily",70))
        r.fail("daily",api_errors.Failure("server_error",503),70)
        self.assertEqual(r.snapshot()["daily"]["retry_at"],190)

    def test_retry_after_and_monthly_limit(self):
        r=api_errors.RetryState()
        r.fail("now",api_errors.Failure("rate_limit",429),1000,"300")
        self.assertEqual(r.snapshot()["global"]["retry_at"],1300)
        when=format_datetime(datetime.fromtimestamp(2000,timezone.utc),usegmt=True)
        self.assertEqual(api_errors.retry_after_seconds(when,1000),1000)
        self.assertEqual(api_errors.retry_after_seconds("malformed",1000),0)
        r.fail("now",api_errors.Failure("monthly_limit",429),1300)
        self.assertFalse(r.allowed("daily",1300+3600))
        self.assertTrue(r.allowed("daily",1300+86400))

    def test_snapshot_cannot_mutate_policy(self):
        r=api_errors.RetryState()
        r.fail("now",api_errors.Failure("timeout"),1000)
        r.snapshot()["now"]["retry_at"]=0
        self.assertFalse(r.allowed("now",1001))


class ProbeTests(unittest.TestCase):
    def test_real_config_probe_error_mapping(self):
        tree=ast.parse((ROOT/"config_flow.py").read_text(encoding="utf8"))
        node=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=="_validate_credentials")
        cfg={"host":"example.qweatherapi.com","api_key":"synthetic"}
        response=[None]
        def get(*args,**kwargs):
            if isinstance(response[0],Exception):raise response[0]
            return response[0]
        ns={"requests":SimpleNamespace(get=get,exceptions=requests.exceptions),
            "AuthProvider":auth.AuthProvider,"normalize_host":auth.normalize_host,"InvalidHostError":auth.InvalidHostError,
            "classify_response":api_errors.classify_response,"CONF_HOST":"host"}
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(ROOT/"config_flow.py"),"exec"),ns)
        v=ns["_validate_credentials"]
        for slug,expected,status in [("invalid-host","invalid_host",403),("security-restriction","security_restriction",403),("no-credit","no_credit",403),("over-monthly-limit","monthly_limit",429)]:
            response[0]=SimpleNamespace(status_code=status,json=lambda:problem(status,slug))
            self.assertEqual(v(cfg),expected)
        response[0]=requests.exceptions.Timeout()
        self.assertEqual(v(cfg),"timeout")
        response[0]=requests.exceptions.ConnectionError()
        self.assertEqual(v(cfg),"communication")
        response[0]=SimpleNamespace(status_code=200,json=lambda:{"unexpected":1})
        self.assertEqual(v(cfg),"invalid_response")
        self.assertEqual(v({**cfg,"host":"https://bad/"}),"invalid_host")
        self.assertEqual(v({**cfg,"api_key":""}),"invalid_auth")
