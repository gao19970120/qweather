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

test('warning detail retains active, cancellation and source fields, never invents null urgency', () => {
  const i=card();
  const warning={id:'test-a',title:'测试气象台发布大风黄色预警',sender:'测试气象台',pubTime:'2027-01-01T00:00Z',
    startTime:'2027-01-01T00:05Z',onsetTime:'2027-01-01T02:00Z',endTime:'2027-01-01T04:00Z',
    level:'黄色',severity:'moderate',certainty:'likely',urgency:null,messageType:'update',
    text:'测试内容',criteria:'测试标准',instruction:'测试防御',color:{red:200,green:100,blue:30}};
  const detail=i._renderWarningDialog({warning_status:'active',warning:[warning],warning_cancellations:[{...warning,id:'test-c',messageType:'cancel'}],
    warning_attributions:['https://developer.qweather.com/attribution.html','测试声明']});
  for (const text of ['测试气象台发布大风黄色预警','预计开始','失效','确定性','很可能','预警标准','防御指南','测试防御','近期解除','已解除','测试声明']) assert.ok(detail.includes(text),text);
  assert.doesNotMatch(detail,/紧迫程度/);
  assert.equal(i._getHighestWarningLevel([{level:'白色'},{level:'红色'}]),'红色');
  i._openWarnings(); assert.ok(i.selectedWarningDetail);
  i._handleKeydown({key:'Escape'}); assert.equal(i.selectedWarningDetail,null);
});

test('glance and warning detail distinguish unknown, stale, disabled and clear', () => {
  const i=card();
  const Glance=elements.get('new-weather-glance-card');
  const g=new Glance();
  g.config={entity:'weather.fixture',show_warning:true,show_no_warning:false};
  for (const [status, expected] of [['stale','预警信息待刷新'],['unknown','预警状态未知'],['clear',''],['disabled','']]) {
    g.hass={states:{'weather.fixture':{state:'sunny',attributes:{warning_status:status,warning:[]}}}};
    assert.ok(g._renderWarningLine().includes(expected));
    if(status==='stale') assert.match(i._renderWarningDialog({warning_status:status}),/暂无法确认最新状态/);
    if(status==='unknown') assert.doesNotMatch(i._renderWarningDialog({warning_status:status}),/当前无生效预警/);
  }
});

test('tablet forecast date/time and temperature captions form one large button', () => {
  const i=card(), daily={datetime:todayString(1),native_temperature:10,native_temp_low:-4,temperature_avg:-12.3,
    native_precipitation:125.6,daytime_precipitation_probability:95,daytime_wind_gust:123.5,text:'多云'};
  const range={min:-4,max:10,range:14};
  const d=i._renderForecastItem(daily,range,'daily');
  const heading=/<button[^>]*class="forecast-heading forecast-detail-trigger"[\s\S]*?<\/button>/.exec(d)?.[0];
  assert.ok(heading); assert.match(heading,/class="forecast-time"/); assert.match(heading,/class="forecast-date"/);
  assert.match(heading,/class="forecast-temp-caption"><span>均温<\/span><strong>-12.3°/);
  assert.doesNotMatch(heading,/information-outline/);
  assert.match(d,/class="forecast-rain-probability">昼95%/);
  assert.match(d,/最大阵风|昼阵风/); assert.match(d,/123.5km\/h/);
  const h=i._renderForecastItem({...daily,datetime:todayString()+' 12:00',apparent_temperature:-12.3},range,'hourly');
  assert.match(h,/class="forecast-time">12:00/); assert.match(h,/class="temp-label feels label-below">-12.3°/); assert.doesNotMatch(h,/forecast-temp-caption/);
  const m=i._renderForecastItem(daily,range,'minutely');
  assert.doesNotMatch(m,/forecast-detail-trigger|forecast-temp-caption/);
  i.entity={attributes:{daily_forecast:Array.from({length:7},()=>daily)}};
  assert.match(i._renderForecast(),/repeat\(7, minmax\(104px, 1fr\)\)/);
});

test('curve uses layout geometry rather than scaled screen coordinates', () => {
  const i=card(), points=[];
  i.entity={attributes:{daily_forecast:[{datetime:todayString(),native_temperature:10,native_temp_low:0},{datetime:todayString(1),native_temperature:8,native_temp_low:2}]}};
  const zone={offsetTop:73,offsetLeft:7,offsetWidth:96,offsetHeight:124};
  const cards=[0,120].map(offsetLeft=>({offsetLeft,offsetTop:0,offsetWidth:112,clientTop:1,clientLeft:1,querySelector:()=>zone}));
  const ctx={setTransform(){},clearRect(){},beginPath(){},moveTo(x,y){points.push([x,y]);},bezierCurveTo(){},stroke(){}};
  const canvas={parentElement:{clientWidth:232},style:{},getContext:()=>ctx};
  i.shadowRoot={querySelector:()=>canvas,querySelectorAll:()=>cards};
  i._drawForecastCurves();
  assert.equal(canvas.style.top,'74px'); assert.equal(canvas.style.width,'232px'); assert.equal(canvas.style.height,'124px');
  assert.deepEqual(points[0],[56,26]);
  assert.deepEqual(points[1],[56,102]);
});

test('tablet metric typography separates the number and unit without changing labels', () => {
  const i=card();
  const rendered=i._renderMetricReading('12.4km/h · 3级').join('');
  assert.match(rendered,/class="metric-number">12.4<\/span>/);
  assert.match(rendered,/class="metric-unit">km\/h<\/span>/);
  assert.match(rendered,/secondary-reading/);
  assert.match(rendered,/class="metric-number">3<\/span>/);
  assert.match(i._renderMetricReading('0% · -2°').join(''),/compact-unit/);
  assert.match(i._renderMetricReading('--').join(''),/--/);
});

test('tablet keeps the original 350 font weight throughout, including semantic strong tags', () => {
  const css=String(Card.styles);
  const weights=[...css.matchAll(/font-weight:\s*([^;]+);/g)].map(m=>m[1]);
  assert.ok(weights.length>10);
  assert.ok(weights.every(weight=>weight==='350'));
  assert.match(css,/strong, b\s*\{\s*font-weight: 350;/);
  assert.match(css,/font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Segoe UI", sans-serif;/);
});

test('hourly curves use a common range, explicit missing values and noncolliding label sides', () => {
  const i=card();
  const rows=[{native_temperature:4,apparent_temperature:-6},{native_temperature:8,apparent_temperature:10},
    {native_temperature:0,apparent_temperature:null},{native_temperature:2,apparent_temperature:2}];
  assert.deepEqual(JSON.parse(JSON.stringify(i._getTemperatureRange(rows,'hourly'))),{min:-6,max:10,range:16});
  assert.equal(i._getTemperatureRange(rows,'daily').min,0);
  assert.equal(i._getTemperatureRange(rows,'minutely').max,8);
  assert.equal(i._hourlyLabelSides(4,4).air,'label-above');
  assert.equal(i._hourlyLabelSides(4,4).feels,'label-below');
  assert.equal(i._hourlyLabelSides(4,5).air,'label-below');
  assert.equal(i._hourlyLabelSides(4,5).feels,'label-above');
  assert.equal(i._hourlyLabelSides(null,0).feels,'label-above');
  const r=i._getTemperatureRange(rows,'hourly');
  const h=i._renderForecastItem({...rows[3],datetime:todayString()+' 13:00'},r,'hourly');
  assert.match(h,/temp-dot feels/); assert.match(h,/temp-label hourly label-above/); assert.match(h,/temp-label feels label-below/);
  const missing=i._renderForecastItem({...rows[2],datetime:todayString()+' 14:00'},r,'hourly');
  assert.doesNotMatch(missing,/temp-dot feels/);
  i.entity={attributes:{hourly_forecast:rows}};
  assert.match(i._renderHourlyLegend(),/气温/); assert.match(i._renderHourlyLegend(),/体感温度/);
  i.entity={attributes:{hourly_forecast:[rows[2]]}};
  assert.match(i._renderHourlyLegend(),/暂无/);
});
test('hourly draws solid air and dashed feels-like, breaks gaps, and redraws when only feels-like changes', () => {
  const i=card(); i.forecastMode='hourly';
  const rows=[
    {datetime:todayString()+' 11:00',native_temperature:4,apparent_temperature:4},
    {datetime:todayString()+' 12:00',native_temperature:5,apparent_temperature:null},
    {datetime:todayString()+' 13:00',native_temperature:6,apparent_temperature:7},
    {datetime:todayString()+' 14:00',native_temperature:7,apparent_temperature:3},
  ];
  i.entity={attributes:{hourly_forecast:rows}};
  const zone={offsetTop:55,offsetLeft:7,offsetWidth:96,offsetHeight:142};
  const cards=[0,120,240,360].map(offsetLeft=>({offsetLeft,offsetTop:0,offsetWidth:112,clientTop:1,clientLeft:1,querySelector:()=>zone}));
  const strokes=[];let dash=[],moves=0,beziers=0;
  const ctx={setTransform(){},clearRect(){},beginPath(){moves=beziers=0;},moveTo(){moves++;},bezierCurveTo(){beziers++;},
    setLineDash(value){dash=Array.from(value);},stroke(){strokes.push({dash:[...dash],moves,beziers});}};
  const canvas={parentElement:{clientWidth:472},style:{},getContext:()=>ctx};
  i.shadowRoot={querySelector:()=>canvas,querySelectorAll:()=>cards};
  i._drawForecastCurves();
  assert.equal(canvas.style.height,'142px');
  assert.deepEqual(strokes,[{dash:[],moves:1,beziers:3},{dash:[6,5],moves:2,beziers:1}]);
  i._drawForecastCurves();assert.equal(strokes.length,2);
  rows[0].apparent_temperature=2;
  i._drawForecastCurves();assert.equal(strokes.length,4);
});

test('tablet temperatures retain API hundredths, zero and missing without padding or rounding other metrics', () => {
  const i=card();
  assert.equal(i._formatTemp(9.23),'9.23');
  assert.equal(i._formatTemp(-3.47),'-3.47');
  assert.equal(i._formatTemp(0),'0');
  assert.equal(i._formatTemp(null),'--');
  assert.equal(i._metricValue(-3.47,'°'),'-3.47°');
  assert.equal(i._metricValue(3.3,'°'),'3.3°');
  assert.equal(i._metricValue(9.23,'km/h'),'9.2km/h');
  assert.match(i._renderMetrics({apparent_temperature:-3.47,dew_point:0.01}),/-3.47°/);
  const h={datetime:todayString()+' 15:00',native_temperature:9.23,apparent_temperature:-3.47};
  const detail=i._renderForecastDetail({mode:'hourly',item:h});
  assert.match(detail,/9.23°/);
  assert.match(detail,/-3.47°/);
  const chart=i._renderForecastItem(h,i._getTemperatureRange([h],'hourly'),'hourly');
  assert.match(chart,/9.23°/);
  assert.match(chart,/-3.47°/);
  const d={datetime:todayString(1),native_temperature:10.95,native_temp_low:-3.74,temperature_avg:3.66};
  assert.match(i._renderForecastDetail({mode:'daily',item:d}),/3.66°/);
});
