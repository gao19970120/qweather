
"""
QWeather 配置流程模块
此模块处理 QWeather 插件的配置流程，包括用户输入验证、API 密钥验证和位置选择。
"""
import logging
import requests
import json
import sys
import time
import homeassistant.helpers.config_validation as cv
from homeassistant.const import CONF_HOST, CONF_API_KEY, CONF_NAME, ATTR_ENTITY_ID
from collections import OrderedDict
from homeassistant import config_entries
from homeassistant.core import callback
from .const import (
    DOMAIN,
    CONF_ZONE_OR_DEVICE,
    CONF_STARTTIME,
    CONF_UPDATE_INTERVAL,
    CONF_NO_UPDATE_AT_NIGHT,
    CONF_ENABLE_HOURLY,
    CONF_ENABLE_WARNING,
    CONF_ENABLE_AIR,
    CONF_ENABLE_YESTERDAY,
    CONF_ENABLE_INDICES,
    CONF_ENABLE_MINUTELY,
    )
import voluptuous as vol
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from .auth import AUTH_TYPE, JWT, API_KEY, JWT_FIELDS, AuthProvider, merge_auth, normalize_host, InvalidHostError

from .api_errors import classify_response

_LOGGER = logging.getLogger(__name__)

def _auth_choice(config=None, *, new=False):
    """Choose the mode first; HA renders a different schema on the next step."""
    config = config or {}
    default = config.get(AUTH_TYPE) or (JWT if new else API_KEY)
    return vol.Schema({
        vol.Required(AUTH_TYPE, default=default): vol.In({JWT: "JWT (Ed25519)", API_KEY: "API Key"}),
    })


def _credential_schema(mode, config, saved=None):
    """Only display the selected credentials; never preload secret values."""
    saved = saved or {}
    keep_existing = (saved.get(AUTH_TYPE) or API_KEY) == mode
    if mode == API_KEY:
        marker = vol.Optional if keep_existing and saved.get(CONF_API_KEY) else vol.Required
        return {marker(CONF_API_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}
    if mode != JWT:
        raise ValueError("Unknown authentication type")
    fields = {}
    for field in JWT_FIELDS[:-1]:
        value = config.get(field)
        marker = vol.Required(field, default=value) if value else vol.Required(field)
        fields[marker] = str
    marker = vol.Optional if keep_existing and saved.get("jwt_private_key") else vol.Required
    fields[marker("jwt_private_key")] = TextSelector(TextSelectorConfig(multiline=True))
    return fields


def _validate_credentials(config):
    """Probe v1 and classify errors; never return response text or credential."""
    try:
        host = normalize_host(config.get(CONF_HOST))
        headers = AuthProvider(config).headers()
    except InvalidHostError:
        return "invalid_host"
    except ValueError:
        return "invalid_auth"
    try:
        response = requests.get(
            f"https://{host}/weather/v1/current/39.92/116.41",
            headers=headers, timeout=10, allow_redirects=False,
        )
    except requests.exceptions.Timeout:
        return "timeout"
    except requests.exceptions.RequestException:
        return "communication"
    try:
        result = response.json()
    except ValueError:
        result = None
    failure = classify_response(response.status_code, result)
    if failure:
        return failure.category
    if not isinstance(result, dict) or "validTime" not in result or "temperature" not in result:
        return "invalid_response"
    return None


@config_entries.HANDLERS.register(DOMAIN)

#新建集成
class QWeatherConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        # 获取此处理器的选项流程
        return QweatherOptionsFlow(config_entry)

    def __init__(self):
        """Initialize."""
        self._errors = {}
        self.user_input = {}
    
    async def async_step_user(self, user_input=None):
        """Select authentication before requesting any credentials."""
        if user_input is not None:
            if user_input[AUTH_TYPE] == JWT:
                return await self.async_step_jwt()
            return await self.async_step_api_key()
        return self.async_show_form(step_id="user", data_schema=_auth_choice(new=True))

    async def async_step_api_key(self, user_input=None):
        return await self._async_credentials(API_KEY, user_input)

    async def async_step_jwt(self, user_input=None):
        return await self._async_credentials(JWT, user_input)

    async def _async_credentials(self, mode, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                config = merge_auth({}, {**user_input, AUTH_TYPE: mode})
            except InvalidHostError:
                errors["base"] = "invalid_host"
            except ValueError:
                errors["base"] = "invalid_auth"
            else:
                error = await self.hass.async_add_executor_job(_validate_credentials, config)
                if not error:
                    self.user_input = config
                    return await self.async_step_mode()
                errors["base"] = error
        values = user_input or {}
        data_schema = vol.Schema({
            vol.Required(CONF_NAME, default=values.get(CONF_NAME, "我的家")): str,
            vol.Required(CONF_HOST, default=values.get(CONF_HOST, "")): str,
            **_credential_schema(mode, values),
        })
        return self.async_show_form(step_id=mode, data_schema=data_schema, errors=errors)

    async def async_step_mode(self, user_input=None):
        """第2步：选择模式（选择设备或城市搜索）"""
        self._errors = {}
        
        if user_input is not None:
            # 检查城市搜索模式是否已存在
            if user_input["location_mode"] == "城市搜索":
                # 检查是否已经存在使用城市搜索模式的集成
                for entry in self.hass.config_entries.async_entries(DOMAIN):
                    if entry.data.get("location_mode") == "城市搜索":
                        self._errors["base"] = "城市搜索模式只能添加1次集成"
                        return await self._show_mode_form(user_input)
            
            # 保存模式选择
            self.user_input.update(user_input)
            
            # 根据选择的模式进入不同的步骤
            if user_input["location_mode"] == "选择设备":
                return await self.async_step_device()
            else:
                return await self.async_step_city()
        
        return await self._show_mode_form(user_input)
    
    async def _show_mode_form(self, user_input=None):
        """显示第2步表单：选择模式"""
        if user_input is None:
            user_input = {}
        
        # 检查是否已存在城市搜索模式的集成
        city_search_exists = False
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if entry.data.get("location_mode") == "城市搜索":
                city_search_exists = True
                break
        
        # 如果已存在城市搜索模式，则只提供选择设备选项
        if city_search_exists:
            data_schema = vol.Schema({
                vol.Required("location_mode", default="选择设备"): vol.In(["选择设备"]),
            })
        else:
            data_schema = vol.Schema({
                vol.Required("location_mode", default="选择设备"): vol.In(["选择设备", "城市搜索"]),
            })
        
        return self.async_show_form(
            step_id="mode",
            data_schema=data_schema,
            errors=self._errors,
        )
    
    async def async_step_device(self, user_input=None):
        """第3步A：选择设备"""
        self._errors = {}
        
        if user_input is not None:
            if CONF_ZONE_OR_DEVICE in user_input:
                # 验证实体是否存在
                entity_id = user_input[CONF_ZONE_OR_DEVICE].split("(")[-1].split(")")[0].strip()
                entity_state = self.hass.states.get(entity_id)  # 获取真正的实体对象
                
                # 验证实体是否有经纬度属性
                if "longitude" not in entity_state.attributes or "latitude" not in entity_state.attributes:
                    self._errors["base"] = f"{entity_id} 实体没有经纬度属性"
                    return await self._show_device_form(user_input)
                
                # 保存设备选择
                self.user_input.update(user_input)
                
                # 进入第4步：更新周期设置
                return await self.async_step_update_interval()
            else:
                self._errors["base"] = "请选择设备或区域"
                return await self._show_device_form(user_input)
        
        return await self._show_device_form(user_input)
    
    async def _show_device_form(self, user_input=None):
        """显示第3步A表单：选择设备"""
        if user_input is None:
            user_input = {}
        
        # 获取所有 zone 和 device_tracker 实体
        zone_entities = [
            f"{state.attributes.get('friendly_name', state.entity_id)} ({state.entity_id})" for state in self.hass.states.async_all()
            if state.domain == "zone"
        ]
        device_tracker_entities = [
            f"{state.attributes.get('friendly_name', state.entity_id)} ({state.entity_id})" for state in self.hass.states.async_all()
            if state.domain == "device_tracker"
        ] 
 
        # 合并实体列表
        entity_list = zone_entities + device_tracker_entities
        
        data_schema = vol.Schema({
            vol.Required(CONF_ZONE_OR_DEVICE, default=user_input.get(CONF_ZONE_OR_DEVICE, "")): vol.In(entity_list),
        })
        
        return self.async_show_form(
            step_id="device",
            data_schema=data_schema,
            errors=self._errors,
        )
    
    async def async_step_city(self, user_input=None):
        """第3步B：输入城市"""
        self._errors = {}
        
        if user_input is not None:
            # 保存城市输入
            self.user_input.update(user_input)
            
            # 进入第4步：更新周期设置
            return await self.async_step_update_interval()
        
        return await self._show_city_form(user_input)
    
    async def _show_city_form(self, user_input=None):
        """显示第3步B表单：输入城市"""
        if user_input is None:
            user_input = {}
        
        data_schema = vol.Schema({
            vol.Required("城市搜索", default=user_input.get("城市搜索", "北京")): str,
        })
        
        return self.async_show_form(
            step_id="city",
            data_schema=data_schema,
            errors=self._errors,
        )
    
    async def async_step_update_interval(self, user_input=None):
        """第4步：设置更新周期"""
        self._errors = {}
        
        if user_input is not None:
            # 保存更新周期设置，确保转为整数
            if CONF_UPDATE_INTERVAL in user_input:
                user_input[CONF_UPDATE_INTERVAL] = int(user_input[CONF_UPDATE_INTERVAL])
            self.user_input.update(user_input)
            
            # 进入第5步：API功能选择
            return await self.async_step_api_features()
        
        return await self._show_update_interval_form(user_input)
    
    async def async_step_api_features(self, user_input=None):
        """第5步：选择API功能"""
        self._errors = {}

        if user_input is not None:
            # 验证：启用分钟预警必须启用小时预警
            if user_input.get(CONF_ENABLE_MINUTELY) and not user_input.get(CONF_ENABLE_HOURLY):
                self._errors["base"] = "启用分钟预警必须先启用小时预警"
                return await self._show_api_features_form(user_input)

            # 保存API功能设置
            self.user_input.update(user_input)

            # 创建配置条目
            await self.async_set_unique_id(f"qweather_{self.user_input[CONF_NAME].replace(' ', '_')}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=self.user_input[CONF_NAME],
                data=self.user_input
           )

        return await self._show_api_features_form(user_input)

    async def _show_update_interval_form(self, user_input=None):
        """显示第4步表单：设置更新周期"""
        if user_input is None:
            user_input = {}

        UPDATE_INTERVAL_OPTIONS = {"10": "10分钟", "20": "20分钟", "30": "30分钟", "60": "60分钟", "99999": "99999分钟"}
        # 确保 default 值在允许列表中
        current_interval = str(user_input.get(CONF_UPDATE_INTERVAL, 60))
        if current_interval not in UPDATE_INTERVAL_OPTIONS:
            current_interval = "60"

        data_schema = vol.Schema({
            vol.Required(CONF_UPDATE_INTERVAL, default=current_interval): vol.In(UPDATE_INTERVAL_OPTIONS),
            vol.Required(CONF_NO_UPDATE_AT_NIGHT, default=user_input.get(CONF_NO_UPDATE_AT_NIGHT, False)): bool,
            vol.Optional("minutely_update_interval_minutes", default=int(user_input.get("minutely_update_interval_minutes", 15))): vol.All(vol.Coerce(int), vol.Range(min=5, max=60)),
            vol.Optional("warning_refresh_interval_minutes", default=int(user_input.get("warning_refresh_interval_minutes", 0))): vol.All(vol.Coerce(int), vol.Range(min=0, max=60)),
        })

        return self.async_show_form(
            step_id="update_interval",
            data_schema=data_schema,
            errors=self._errors,
        )

    async def _show_api_features_form(self, user_input=None):
        """显示第5步表单：选择API功能"""
        if user_input is None:
            user_input = {}

        data_schema = vol.Schema({
            vol.Required(CONF_ENABLE_HOURLY, default=user_input.get(CONF_ENABLE_HOURLY, False)): bool,
            vol.Required(CONF_ENABLE_MINUTELY, default=user_input.get(CONF_ENABLE_MINUTELY, False)): bool,
            vol.Required(CONF_ENABLE_WARNING, default=user_input.get(CONF_ENABLE_WARNING, False)): bool,
            vol.Required(CONF_ENABLE_AIR, default=user_input.get(CONF_ENABLE_AIR, False)): bool,
            vol.Required(CONF_ENABLE_YESTERDAY, default=user_input.get(CONF_ENABLE_YESTERDAY, False)): bool,
            vol.Required(CONF_ENABLE_INDICES, default=user_input.get(CONF_ENABLE_INDICES, False)): bool,
        })

        return self.async_show_form(
            step_id="api_features",
            data_schema=data_schema,
            errors=self._errors,
        )

    async def async_step_import(self, user_input):
        # 如果是城市搜索模式，检查是否已存在
        if user_input.get("location_mode") == "城市搜索":
            for entry in self._async_current_entries():
                if entry.data.get("location_mode") == "城市搜索":
                    return self.async_abort(reason="city_search_already_exists")
        
        # 对于其他模式，允许多次添加
        return self.async_create_entry(title="configuration.yaml", data=user_input)
    
    async def _check_existing(self, host):
        for entry in self._async_current_entries():
            if host == entry.data.get(CONF_NAME):
                return True

class QweatherOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self._config_entry = config_entry
        self._errors = {}

    def _saved_config(self):
        return {**self._config_entry.options, **self._config_entry.data}

    async def async_step_init(self, user_input=None):
        """Keep the current mode selected by default for existing entries."""
        if user_input is not None:
            if user_input[AUTH_TYPE] == JWT:
                return await self.async_step_jwt()
            return await self.async_step_api_key()
        return self.async_show_form(step_id="init", data_schema=_auth_choice(self._saved_config()))

    async def async_step_api_key(self, user_input=None):
        return await self._async_credentials(API_KEY, user_input)

    async def async_step_jwt(self, user_input=None):
        return await self._async_credentials(JWT, user_input)

    async def _async_credentials(self, mode, user_input=None):
        saved_config = self._saved_config()
        errors = {}
        if user_input is not None:
            if user_input.get(CONF_ENABLE_MINUTELY) and not user_input.get(CONF_ENABLE_HOURLY):
                errors["base"] = "minutely_requires_hourly"
            else:
                try:
                    updated = merge_auth(saved_config, {**user_input, AUTH_TYPE: mode})
                    updated[CONF_UPDATE_INTERVAL] = int(updated[CONF_UPDATE_INTERVAL])
                except InvalidHostError:
                    errors["base"] = "invalid_host"
                except (ValueError, KeyError):
                    errors["base"] = "invalid_auth"
                else:
                    error = await self.hass.async_add_executor_job(_validate_credentials, updated)
                    if not error:
                        self.hass.config_entries.async_update_entry(self._config_entry, data=updated)
                        # Preserve noncredential options for older consumers; secrets live in data.
                        safe_options = {key: value for key, value in updated.items() if key not in (CONF_API_KEY, *JWT_FIELDS)}
                        return self.async_create_entry(title="", data=safe_options)
                    errors["base"] = error
        config = dict(saved_config)
        if (saved_config.get(AUTH_TYPE) or API_KEY) != mode:
            for field in (CONF_API_KEY, *JWT_FIELDS):
                config.pop(field, None)
        config.update(user_input or {})
        intervals = {"10": "10分钟", "20": "20分钟", "30": "30分钟", "60": "60分钟", "99999": "99999分钟"}
        saved = str(config.get(CONF_UPDATE_INTERVAL, 30))
        if saved not in intervals:
            intervals[saved] = saved + "分钟"
        schema = {
            vol.Required(CONF_HOST, default=config.get(CONF_HOST, "")): str,
            **_credential_schema(mode, config, saved_config),
            vol.Required(CONF_UPDATE_INTERVAL, default=saved): vol.In(intervals),
            vol.Required(CONF_NO_UPDATE_AT_NIGHT, default=config.get(CONF_NO_UPDATE_AT_NIGHT, False)): bool,
            vol.Optional("minutely_update_interval_minutes", default=int(config.get("minutely_update_interval_minutes", 15))): vol.All(vol.Coerce(int), vol.Range(min=5, max=60)),
            vol.Optional("warning_refresh_interval_minutes", default=int(config.get("warning_refresh_interval_minutes", 0))): vol.All(vol.Coerce(int), vol.Range(min=0, max=60)),
        }
        for field in (CONF_ENABLE_HOURLY, CONF_ENABLE_MINUTELY, CONF_ENABLE_WARNING, CONF_ENABLE_AIR, CONF_ENABLE_YESTERDAY, CONF_ENABLE_INDICES):
            schema[vol.Required(field, default=config.get(field, False))] = bool
        return self.async_show_form(step_id=mode, data_schema=vol.Schema(schema), errors=errors)
