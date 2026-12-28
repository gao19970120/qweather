"""Exercise both real flow classes with voluptuous and a minimal HA harness.

Run with voluptuous installed. No network or real credentials.
"""
import ast
import json
import logging
from types import SimpleNamespace
import unittest

import voluptuous as vol

from test_independent_v1 import ROOT, auth, load


class Selector:
    def __init__(self, config):
        self.config = config

    def __call__(self, value):
        return str(value)


class Harness:
    def __init_subclass__(cls, domain=None, **kwargs):
        super().__init_subclass__(**kwargs)

    def async_show_form(self, **kwargs):
        return {"type": "form", **kwargs}

    def async_create_entry(self, **kwargs):
        return {"type": "create_entry", **kwargs}


class FakeHA:
    def __init__(self):
        self.probe_error = None
        self.writes = []
        self.config_entries = SimpleNamespace(
            async_entries=lambda domain: [],
            async_update_entry=lambda entry, **kw: self.writes.append(kw),
        )

    async def async_add_executor_job(self, method, data):
        auth.AuthProvider(data)
        return self.probe_error


def classes():
    tree = ast.parse((ROOT / "config_flow.py").read_text(encoding="utf8"))
    names = {"_auth_choice", "_credential_schema", "QWeatherConfigFlow", "QweatherOptionsFlow"}
    nodes = [n for n in tree.body if getattr(n, "name", None) in names]
    classes = [n for n in nodes if isinstance(n, ast.ClassDef)]
    for n in classes:
        n.decorator_list = []
    const = load("const")
    ns = {
        **vars(const), **vars(auth), "vol": vol, "logging": logging,
        "config_entries": SimpleNamespace(ConfigFlow=Harness, OptionsFlow=Harness),
        "TextSelector": Selector, "TextSelectorConfig": lambda **kw: kw,
        "TextSelectorType": SimpleNamespace(PASSWORD="password"), "callback": lambda f: f,
        "CONF_HOST": "host", "CONF_API_KEY": "api_key", "CONF_NAME": "name",
        "_validate_credentials": lambda config: None,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ROOT / "config_flow.py"), "exec"), ns)
    return ns["QWeatherConfigFlow"], ns["QweatherOptionsFlow"]


def keys(form):
    return {str(k.schema) for k in form["data_schema"].schema}


def default(form, field):
    return next(k.default() for k in form["data_schema"].schema if k.schema == field)


def mk_jwt():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    key = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode()
    return dict(zip(auth.JWT_FIELDS, ["QTEST", "PTEST", "KTEST", key]))


class FlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.New, self.Options = classes()
        self.host = "example.qweatherapi.com"
        self.saved = {"host": self.host, "api_key": "synthetic", "update_interval_minutes": 30, "enable_hourly": True}

    def new(self):
        flow = self.New()
        flow.hass = FakeHA()
        return flow

    def options(self, saved=None):
        flow = self.Options(SimpleNamespace(data=self.saved if saved is None else saved, options={}))
        flow.hass = FakeHA()
        return flow

    async def test_new_choice_defaults_jwt_and_routes(self):
        f = self.new()
        choice = await f.async_step_user()
        self.assertEqual(keys(choice), {auth.AUTH_TYPE})
        self.assertEqual(default(choice, auth.AUTH_TYPE), auth.JWT)
        for mode, expected in [(auth.JWT, set(auth.JWT_FIELDS)), (auth.API_KEY, {"api_key"})]:
            form = await f.async_step_user({auth.AUTH_TYPE: mode})
            self.assertEqual(form["step_id"], mode)
            self.assertEqual(keys(form), {"name", "host"} | expected)
            with self.assertRaises(vol.Invalid):
                form["data_schema"]({"name": "test", "host": self.host})

    async def test_options_legacy_keeps_key_and_shows_no_jwt(self):
        f = self.options()
        choice = await f.async_step_init()
        self.assertEqual(keys(choice), {auth.AUTH_TYPE})
        self.assertEqual(default(choice, auth.AUTH_TYPE), auth.API_KEY)
        form = await f.async_step_init({auth.AUTH_TYPE: auth.API_KEY})
        self.assertIn("api_key", keys(form))
        self.assertTrue(set(auth.JWT_FIELDS).isdisjoint(keys(form)))
        values = form["data_schema"]({})
        result = await f.async_step_api_key(values)
        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(f.hass.writes[0]["data"]["api_key"], "synthetic")
        self.assertNotIn("api_key", result["data"])

    async def test_switch_to_jwt_requires_new_secret_and_validates_before_save(self):
        f = self.options()
        form = await f.async_step_init({auth.AUTH_TYPE: auth.JWT})
        self.assertTrue(set(auth.JWT_FIELDS).issubset(keys(form)))
        self.assertNotIn("api_key", keys(form))
        with self.assertRaises(vol.Invalid):
            form["data_schema"]({})
        values = form["data_schema"](mk_jwt())
        f.hass.probe_error = "invalid_auth"
        retry = await f.async_step_jwt(values)
        self.assertEqual(retry["step_id"], auth.JWT)
        self.assertEqual(retry["errors"]["base"], "invalid_auth")
        self.assertEqual(f.hass.writes, [])
        self.assertEqual(default(retry, "jwt_developer_id"), "QTEST")
        for field in auth.SECRET_FIELDS:
            self.assertFalse(any(k.schema == field and k.default is not vol.UNDEFINED for k in retry["data_schema"].schema))
        f.hass.probe_error = None
        result = await f.async_step_jwt(values)
        data = f.hass.writes[0]["data"]
        self.assertEqual(data[auth.AUTH_TYPE], auth.JWT)
        self.assertNotIn("api_key", data)
        self.assertTrue(set(auth.JWT_FIELDS).isdisjoint(result["data"]))
        self.assertEqual(data["update_interval_minutes"], 30)

    async def test_existing_jwt_can_keep_key_but_switching_requires_apikey(self):
        jwt = mk_jwt()
        f = self.options({"host": self.host, "auth_type": auth.JWT, "update_interval_minutes": 30, **jwt})
        form = await f.async_step_init()
        self.assertEqual(default(form, auth.AUTH_TYPE), auth.JWT)
        jwt_form = await f.async_step_init({auth.AUTH_TYPE: auth.JWT})
        values = jwt_form["data_schema"]({})
        self.assertNotIn("jwt_private_key", values)
        result = await f.async_step_jwt(values)
        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(f.hass.writes[0]["data"]["jwt_private_key"], jwt["jwt_private_key"])
        key_form = await f.async_step_init({auth.AUTH_TYPE: auth.API_KEY})
        with self.assertRaises(vol.Invalid):
            key_form["data_schema"]({})

    async def test_new_valid_key_proceeds_to_location_and_no_other_credentials(self):
        f = self.new()
        form = await f.async_step_user({auth.AUTH_TYPE: auth.API_KEY})
        result = await f.async_step_api_key(form["data_schema"]({"name": "test", "host": self.host, "api_key": "synthetic"}))
        self.assertEqual(result["step_id"], "mode")
        self.assertEqual(f.user_input[auth.AUTH_TYPE], auth.API_KEY)
        self.assertTrue(set(auth.JWT_FIELDS).isdisjoint(f.user_input))

    def test_mode_switch_cannot_reuse_stale_inactive_secret(self):
        previous = {**self.saved, **mk_jwt()}
        with self.assertRaises(ValueError):
            auth.merge_auth(previous, {"auth_type": auth.JWT})

    def test_translations_match_each_schema(self):
        for lang in ("en","zh-Hans"):
            obj=json.loads((ROOT/"translations"/(lang+".json")).read_text(encoding="utf8"))
            for kind, choose in (("config","user"),("options","init")):
                steps=obj[kind]["step"]
                self.assertEqual(set(steps[choose]["data"]), {auth.AUTH_TYPE})
                self.assertNotIn("api_key", steps["jwt"]["data"])
                self.assertTrue(set(auth.JWT_FIELDS).isdisjoint(steps["api_key"]["data"]))
                self.assertTrue(set(auth.JWT_FIELDS).issubset(steps["jwt"]["data"]))
