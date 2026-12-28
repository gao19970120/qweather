# 独立版 QWeather 迁移记录
日期：2026-12-28。维护分支：independent-v1。

## 基线
以 173 实际部署的 QWeather 6.9 / new_weather 1.0.0 为基线（提交 288c350），而不是 upstream main 或旧 fork 的版本标签。包含现场服务、卡片及新图标；未复制 HA 的配置、数据库、账号、密钥、备份和运行时缓存。旧仓库内未部署的静态资源仍保留便于兼容。之后仅在本分支独立维护；不自动合并 xiaoshi 更新。保留原著作权和许可证。

## API 现状和 beta 迁移
- current /weather/v1/current/{lat}/{lon}, daily /weather/v1/daily/{lat}/{lon}?days=10, hourly /weather/v1/hourly/{lat}/{lon}?hours=24，加 localTime=true。保持原 10 天、24 小时和实体/属性格式，坐标顺序和量纲显式转换。
- AQI /airquality/v1/current、预警 /weatheralert/v1/current 已经迁移；GeoAPI、分钟降水、生活指数继续现有接口，不机械替换所有 v7。
- 日预报官方样例无 pressure、visibility，不填 0。昼/夜降水相加是按接口给出的时段汇总，并非额外的全天实测；仍需现场验证。
- 新属性提供逐小时体感、阵风、降水强度、类型、UV、能见度；逐日均温、昼夜降水概率和阵风。先增量输出，不重画 UI。保留来源声明及 v1 数据归因元数据。30 天/240 小时能力可后续变为选项；默认不增加请求量和 HA state attribute 体积。
- 旧版新增/选项流程输出完整配置和请求头，已移除；统一通过 auth provider，禁止把 key 拼进 Geo URL，不随重定向传递凭据。

## JWT
新条目默认 JWT (Ed25519)，旧 API Key 条目自动继续原认证；用户在 HA 集成选项切换。JWT 需要官方控制台 Developer ID、Project ID、Credential ID 和 PEM 私钥。私钥由用户自行在受信任的本地设置页提供，不能写 Git、聊天或日志。短寿命签名、自动更新 token；失败不自动降级，不混用两种认证。选项修改前用 v1 current 校验，401/403 与额度及通信错误分开。支持专属 QWeather Host；旧共享域名仍可配置但需关注停用。

## 昨日和上小时
1. 昨日继续使用现有官方 v7 Time Machine，在位置或日期改变时获取，成功后不每次天气刷新都重新请求；失败按小时尝试，不把旧日期冒充昨日。新版历史 API 尚未公布，待官方发布替换独立的历史提供者。
2. 上小时从实际收到的 v1 current validTime 快照取上一个小时的最近一条，附来源 recent_qweather_current 和观测时间，短期内存缓存、按位置隔离。单独属性 previous_hour_weather，避免向 HA 未来预报服务塞过去的记录。初次运行、重启、缺失数据或切换地点时可能没有值，不填 0 或拿预报冒充观测。后续在确认数据使用许可与 Recorder 实际保留情况后增加已有历史的可选恢复（不额外长期复制第三方数据）；自己的户外传感器可另作独立来源。新版历史服务上线前，不保证无缝补足停机期间历史或昨日全天真实极值。UI 暂不改外观。
3. 如旧接口先停止，显示历史暂不可用；可选其他气象提供者作为明确标注的模型参考而不是伪造和风实况。官方文档 https://dev.qweather.com/docs/api/time-machine/ 和 https://dev.qweather.com/docs/deprecated/ 。

## 其他审计与后续
- 恢复分钟降水独立调度，普通间隔仍 30 分钟（已有配置优先）。避免并发更新，逐接口限额/失败退避和响应校验后续继续完善。测试设备 tracker 位置切换、重启、夜间暂停、重复配置、时区。
- 保留 qweather/new_weather domain、unique_id、服务与配套前端。先在测试环境验证配置 UI、实际 API 样例、卡片及 HA 重载，确认后才备份和更新 173；两套集成一起版本化。此分支为 beta，不是可直接无验证安装的发行版。GitHub main 尚未改；使用 HACS 前需明确选择独立分支/发行版本。
- Windows 离线运行 python -m pytest tests/test_independent_v1.py -q 和 python -m compileall -q custom_components。离线验证：14 项及 10 个子用例通过（包括实际 WeatherData 的模拟 HTTP 主流程、认证校验、历史去重）；随后使用现有 API Key 对官方公开示例坐标执行三次只读 v1 请求，current、daily、hourly 均 HTTP 200 且转换成功，逐日返回 10 条（2026-12-28 至 2027-01-06）、逐小时 24 条。未打印现用 Host 或凭据。JWT 签名已离线验证，真实 JWT 凭据待用户创建；未加载 Home Assistant、未重启或改动 173。


### 7.0.0-beta.2: authentication form

New and existing entries first select JWT or API Key, then show only that method's fields plus common configuration. New entries prefer JWT; existing entries default to their current method. Stored secrets are never prefilled, may be left blank only when preserving the selected mode, and are not reused after switching modes. A failed validation does not save the new credentials.

Form regression tests use voluptuous: `python -m pip install voluptuous` in a test environment, then `python -m unittest discover -s tests`.


### 7.0.0-beta.3: authentication and API errors

- Follow the [QWeather problem JSON error codes](https://dev.qweather.com/docs/resource/error-code/), distinguishing invalid Host (403), unauthorized (401), credential restrictions, insufficient credit, overdue bills, monthly allowance, rate limits, network errors and invalid responses. Unknown error bodies use a safe HTTP fallback; no raw body, full URL, token or private key is logged.
- Keep the last successful state on transient failures and publish a non-secret `api_errors` attribute. Backoff is per endpoint, except credential/account failures and rate limits that pause all routes in that config entry. Respect Retry-After and do not bypass a backoff with manual refresh. Successful requests clear the corresponding error. No extra polling or refresh cadence changes.
- User decision 2026-12-28: keep historical weather unchanged until the new Time Machine API is officially available. Continue using the legacy yesterday API and in-memory previous-hour samples; persistent history and historical provider redesign are deferred.


### New Weather 1.2.0-beta.1: new v1 weather data in the tablet card

The deployed main dashboard uses `custom:new-weather-pad-card`. Its existing glass style, 8 metric tiles, entity switcher, temperature curves, forecast width, AQI, warning, and indices layout are retained. Group humidity/dew point, cloud/UV and wind speed/scale to free two tiles for current precipitation intensity and gust speed. Daily tiles include mean temperature, the highest available day/night precipitation probability and maximum gust; hourly tiles include apparent temperature, precipitation probability and gust. The time/date button opens an on-demand detail dialog with daily day/night fields or hourly intensity, UV and visibility. Missing values show --; real zero values stay zero, and unknown precipitation is not rendered as no rain. Historical day data does not acquire synthetic v1 values. Minute mode and historical sources stay unchanged. Fresh current-hour observation fallback copies v1 metrics and observation time without inventing an hourly amount/probability.

No additional weather API calls and no dashboard entity/configuration changes. Tested Python bridge, Node card logic and actual isolated browser rendering using synthetic values (daily/hourly/history/location switching). Deployed frontend assets are served directly; a full HA restart activates the updated bridge and cache-busting URL.

HA chooses an existing `new-weather-card.js.gz` when the browser advertises gzip, even if `new-weather-card.js` has been updated. The independent repository now includes the matching gzip asset. After any JS change run `python scripts/build_weather_card_gzip.py` and `node --test tests/test_weather_card.cjs`; deploy JS and gzip together. Both identity and gzip responses from 173 were verified to decode to the same new asset.

### QWeather 7.0.0-beta.4 / New Weather 1.2.0-beta.2: warning v1

- [Official warning endpoint](https://dev.qweather.com/docs/api/warning/weather-alert/) and [message lifecycle](https://dev.qweather.com/docs/api/warning/alert-changes/). Query uses the rounded latitude/longitude and local time. The old `warning` list remains compatible, but only current, non-expired alert/update messages belong there. Superseded IDs and cancellation messages are not active; cancellation records remain separately visible for their official validity period.
- New attributes: `warning_status` (active/clear/stale/unknown/disabled), `warning_count` (null when not confirmed), `warning_cancellations`, `warning_last_success`, `warning_attributions`, `warning_data_tag`, `warning_refresh_interval_minutes`. Every warning retains ID, messageType, supersedes, effective/onset/expiry/issued times, headline, sender, severity, urgency, certainty, criteria, instruction, responseTypes, event and icon/color codes. Missing values remain null. An error does not imply clearing.
- Independent interval: 0 inherits the existing weather interval, preserving API call costs; set 10 (minutes) for faster warnings or another interval in integration options. Existing night-pause preference is preserved; stale status is shown once the configured freshness window is exceeded. The normal weather, minute and historical requests retain their configured intervals.
- HA automation event `qweather_warning` has `source_unique_id`, `source_name`, `action` (alert/update/cancel), and `warning` (full normalized message). Only newly observed IDs emit events after initial successful snapshot in each location; repeat polls and startup/reload do not replay existing warnings. Expiry or disappearance is not a fabricated cancellation. For initial/current state, check the weather entity's warning_status and warning_count. The New Weather bridge forwards these attributes automatically. No external notifications are installed.
- Tablet detail shows title, status, timing, severity, confidence, criteria, defensive guidance and source statements; recent cancellations are separated. Glance card distinguishes clear from stale or unknown. No Time Machine or historical source changes.

### New Weather 1.2.0-beta.3: readable tablet layout
- Larger labels and values in the tablet card, forecast and detail panels; separate weekday/time, date and mean/feels-like temperature rows. Full heading opens daily/hourly details (including date itself), no tiny information icon. Minute mode remains non-interactive.
- Rain amount/probability and gust label/value use separate rows. Daily columns fit the available width at a readable minimum of 104 CSS px, then scroll; hourly/minute retain horizontal scrolling. Temperature curves use unscaled layout coordinates and the actual plot area to stay aligned at browser/CSS zoom.
- Frontend-only, no API or historical source changes; compressed JS is shipped alongside source.

### New Weather 1.2.0-beta.4: typography refinement
- Deliberate 13/16/18 px label, reading, heading hierarchy, regular/medium weights, localized system font stack, looser line-height and small consistent spacing. Metric numbers and units are separate visual elements with unchanged accessible readings. Forecast headings align across all days; date/temperature remain separate while the full header is a transparent touch target.
- Softer secondary text, less nested chrome, aligned forecast amount/gust labels, and readable AQI status chip. Existing colors, layout, entity IDs, data and API cadence remain intact.

### New Weather 1.2.0-beta.5: original light font weights
- Restore the tablet card's original font family and uniform 350 weight, including numeric values, selected tabs, forecast titles, status and semantic strong tags. Keep the previously verified layout, font sizes, touch targets, forecast curve and data handling unchanged.

### New Weather 1.2.0-beta.6: hourly temperature and feels-like curves
- Hourly forecasts use a shared temperature range for actual/forecast air temperature and v1 feels-like temperature. Orange solid circle vs lavender dashed hollow diamond, with an inline legend and upper/lower labels that separate on crossing and overlap.
- Remove the duplicate hourly feels-like header, devote that space to the plot; missing values have no marker and break the series. Repaint includes feels-like changes. Daily and minute charts, font weight 350, source/API cadence and history remain unchanged.

### QWeather 7.0.0-beta.5 / New Weather 1.2.0-beta.7: native temperature precision
- HA Core 2026.12.3's weather temperature rounding function recognizes tenths and halves, otherwise rounds to an integer. Setting precision=0.01 is not a valid solution. The local mixin restores only air, apparent and dew-point temperature values to standard state and forecast output using the configured unit, leaving HA Core unchanged. Explicit native values and native unit remain available; bridges prefer these rather than a rounded display value.
- Celsius values retain the API numeric data without padding trailing zeros; actual converted values are rounded to hundredths. The custom hourly/daily/native attributes retain their existing values, standard forecast conversion preserves temperatures including hourly apparent temperature. V2 metric tiles, headline, curve labels, daily mean and forecast detail no longer round temperatures to tenths. Glance header disables its own temperature rounding. No unrelated metric, history, or API request changes.
