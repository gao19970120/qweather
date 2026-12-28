// Offline tests of the actual new_weather card class (no HA credentials/browser).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../custom_components/new_weather/www/new-weather-card.js'), 'utf8')
  .replace(/^import .*;\r?$/m, '');
const elements = new Map();
class LitElement {}
const interpolate = (strings, ...values) => strings.map((s, i) => s + (i < values.length ? flatten(values[i]) : '')).join('');
const flatten = value => Array.isArray(value) ? value.map(flatten).join('') :
  (value === null || value === undefined || typeof value === 'function') ? '' : String(value);
const sandbox = {
  LitElement, html: interpolate, css: interpolate,
  customElements: {get: key => elements.get(key), define: (key,value) => elements.set(key,value)},
  window: {customCards: []}, console: {info() {}, log() {}, warn() {}, error() {}},
  document: {}, Date, Intl, setTimeout, clearTimeout
};
vm.runInNewContext(source, sandbox, {filename:'new-weather-card.js'});
const Card = elements.get('new-weather-pad-card');
const card = () => new Card();

function todayString(offsetDays = 0) {
  const d = new Date();
  d.setDate(d.getDate()+offsetDays);
  return [d.getFullYear(), String(d.getMonth()+1).padStart(2,'0'), String(d.getDate()).padStart(2,'0')].join('-');
}

test('eight metric tiles retain old and show new values, including zero', () => {
  const instance=card();
  const attrs={humidity:0,dew_point:-2,apparent_temperature:0,cloud_coverage:40,uv_index:0,
    precipitation_intensity:0,winddir:'东北',wind_speed:12.3,windscale:3,wind_gust:20.5,pressure:1013,visibility:10};
  const rendered=instance._renderMetrics(attrs);
  assert.equal((rendered.match(/class="metric glass"/g)||[]).length,8);
  assert.match(rendered,/0% · -2°/);
  assert.match(rendered,/0mm\/h/);
  assert.match(rendered,/20.5km\/h/);
  assert.match(rendered,/40% · 0/);
  assert.match(rendered,/12.3km\/h · 3级/);
  assert.doesNotMatch(instance._renderMetrics({}),/NaN|undefined|null/);
  assert.equal(instance._metricValue(null,'%'),'--');
  assert.equal(instance._metricValue(false,'%'),'--');
  assert.equal(instance._precipValue(0.005,'mm/h'),'<0.01mm/h');
});

test('daily day/night probability and maximum gust remain distinct', () => {
  const i=card(), item={datetime:todayString(1),temperature_avg:7.2,daytime_precipitation_probability:0,nighttime_precipitation_probability:50,daytime_wind_gust:12,nighttime_wind_gust:22,uv_index:3};
  const summary=i._forecastV1Summary(item,'daily');
  assert.equal(summary.probability.value,50);
  assert.equal(summary.probability.label,'最高');
  assert.equal(summary.gust.value,22);
  assert.equal(i._dayNightMax(null,0).label,'夜');
  assert.equal(i._dayNightMax(null,0).value,0);
  assert.equal(i._dayNightMax(null,undefined),null);
  const detail=i._renderForecastDetail({item,mode:'daily'});
  assert.match(detail,/白天降水概率/);
  assert.match(detail,/夜间最大阵风/);
  assert.match(detail,/最高紫外线指数/);
});

test('hourly forecast uses new fields; current observation does not invent probability', () => {
  const i=card(), item={datetime:todayString()+' 16:00',native_temperature:4,apparent_temperature:0,wind_gust:16,precipitation_intensity:.25,uv_index:0,probable_precipitation:0,native_precipitation:0};
  const summary=i._forecastV1Summary(item,'hourly');
  assert.equal(summary.temperature,0);
  assert.equal(summary.probability.value,0);
  assert.equal(i._forecastV1Summary({...item,source:'current_observation'},'hourly').probability,null);
  const observed=i._renderForecastDetail({item:{...item,source:'current_observation'},mode:'hourly'});
  assert.match(observed,/当前小时实况/);
  assert.doesNotMatch(observed,/降水概率|小时降水量/);
  assert.match(i._renderForecastDetail({item,mode:'hourly'}),/降水概率/);
});

test('yesterday and minute card data have no invented new history fields', () => {
  const i=card(), item={datetime:todayString(-1),temperature_avg:6,uv_index:0,daytime_wind_gust:20};
  const s=i._forecastV1Summary(item,'daily');
  assert.equal(s.temperature,null);
  assert.equal(s.probability,null);
  assert.equal(s.gust,null);
  assert.match(i._renderForecastDetail({item,mode:'daily'}),/历史天气/);
  assert.doesNotMatch(i._renderForecastDetail({item,mode:'daily'}),/日均温度|最高紫外线指数|降水概率|阵风/);
  assert.equal(i._forecastV1Summary(item,'minutely').gust,null);
});

test('detail opens, closes with escape and pointer capture skips detail trigger', () => {
  const i=card();
  i._openForecastDetail({datetime:todayString()},'daily');
  assert.equal(i.selectedForecastDetail.mode,'daily');
  i._handleKeydown({key:'Escape'});
  assert.equal(i.selectedForecastDetail,null);
  let captured=false;
  i._handleForecastPointerDown({target:{closest:() => ({})},currentTarget:{setPointerCapture(){captured=true;}}});
  assert.equal(captured,false);
});


test('precompressed HA asset decodes exactly to the current JS', () => {
  const js = path.join(__dirname,'../custom_components/new_weather/www/new-weather-card.js');
  const zlib = require('node:zlib');
  assert.deepEqual(zlib.gunzipSync(fs.readFileSync(js+'.gz')), fs.readFileSync(js));
});
