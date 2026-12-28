import { bindSwitch } from './switch.js';
import { esc, fmt } from './common.js';

const money = p => '¥' + fmt(p / 100);
const shortDate = d => d.slice(5).replace('-', '/');

const clamp = (v,min,max) => Math.max(min, Math.min(v,max));

// 两张图均以绘图区左上角为原点，浮窗贴近指针，靠右时翻到左侧。
export function positionPopover(panel, bounds, x, y) {
  const w = panel.offsetWidth, h = panel.offsetHeight;
  const side = x + w + 22 <= bounds.width ? x + 18 : x - w - 18;
  panel.style.left = clamp(side, 2, bounds.width - w - 2) + 'px';
  panel.style.top = clamp(y - h / 2, 2, bounds.height - h - 2) + 'px';
}

let provider = 'listing';

export function drawTrend(section, quote, previous) {
  if (!section) return;
  section.innerHTML = `<div class="history-head"><h3>近 30 日价格走势</h3><div class="legends"></div>
    <div class="chart-switch compact" role="group" aria-label="走势来源">
      <button type="button" data-feed="listing" aria-pressed="${provider==='listing'}">万宝楼</button>
      <button type="button" data-feed="reference" aria-pressed="${provider==='reference'}">爱剑三</button>
    </div></div><div class="plot-area"></div>`;
  const area = section.querySelector('.plot-area');
  const draw = position => {
    const listing = provider === 'listing';
    plot(area, section.querySelector('.legends'), listing ? quote.listingTrend : quote.trend, listing, position);
  };
  bindSwitch(section.querySelector('.chart-switch'), button => {
    if (button.dataset.feed === provider) return;
    provider = button.dataset.feed;
    draw(null);
  });
  draw(previous);
}

function plot(container, legends, points, listing, previous) {
  const label = listing ? '在售最低' : '参考均价';
  const days = (points || []).slice(-30);
  const values = days.flatMap(p => Number.isFinite(p.price) ? [p.price] : []);
  legends.innerHTML = '<span class="history-legend">' + (listing ? '万宝楼在售最低' : '爱剑三日均价') + '</span>';
  if (!values.length) {
    container.innerHTML = '<div class="history-empty fineprint">暂无可用的' + (listing ? '万宝楼在售记录' : '爱剑三每日参考价') + '</div>';
    return;
  }
  const n = days.length;
  const width = 784, height = 172, left = 93, right = width-21, top = 14, bottom = height-30;
  const low = Math.min(...values), high = Math.max(...values);
  const pad = Math.max(2, (high-low)*0.1, high===low ? high*0.025 : 0);
  const floor = Math.max(0,low-pad), ceiling = high+pad;
  const x = i => left + (right-left)*i / Math.max(1,n-1);
  const y = price => top + (ceiling-price)*(bottom-top)/(ceiling-floor);
  const valid = p => Number.isFinite(p.price);
  const dot = (cx,cy,r,cls) => '<circle cx="'+cx+'" cy="'+cy+'" r="'+r+'" class="'+cls+'"/>';
  const first=days.findIndex(valid);
  const empty = first >= 8 ? '<text x="'+((left+x(first))/2)+'" y="'+((top+bottom)/2-12)+
    '" text-anchor="middle">此前暂无记录</text>' : '';
  const axes = Array.from({length:5},(_,i)=>{
    const value = ceiling-(ceiling-floor)*i/4;
    const v = y(value);
    return '<path class="price-axis" d="M'+left+' '+v+'H'+right+'"/>' +
      '<text x="'+(left-10)+'" y="'+(v+4)+'" text-anchor="end">'+money(Math.round(value))+'</text>';
  }).join('');
  const dates = [...new Set([0,5,10,15,20,25,n-1].filter(i=>i<n))].map(i=>
    '<text x="'+x(i)+'" y="'+(height-7)+'" text-anchor="middle">'+esc(shortDate(days[i].day))+'</text>').join('');
  let lines='', dots='';
  days.forEach((p,i)=>{
    if (!valid(p)) return;
    const real = listing || p.samples;
    if (i && valid(days[i-1])) {
      lines += '<path class="price-line'+(real?'':' carried')+'" d="M'+x(i-1)+' '+y(days[i-1].price)+
        'L'+x(i)+' '+y(p.price)+'"/>';
    }
    dots += dot(x(i),y(p.price),real?2.6:2.2,real?'price-dot':'price-dot carried');
  });
  if (!listing && days.some(p=>valid(p)&&!p.samples)) {
    legends.innerHTML += '<span class="history-legend carried">沿用上次</span>';
  }
  container.innerHTML = '<div class="history-canvas">' +
    '<svg viewBox="0 0 '+width+' '+height+'" class="history-plot" tabindex="0" role="slider" ' +
    'aria-label="每日'+label+'，按左右方向键查看" aria-valuemin="1" aria-valuemax="'+n+'">' +
    axes+dates+empty+lines+dots+'<g class="price-selection" visibility="hidden">' +
    '<path class="price-guide"/>'+dot(0,0,4.6,'price-focus')+'</g></svg>' +
    '<output class="chart-popover price-popover" hidden><time></time>' +
    '<span>'+label+'</span><strong></strong><span>'+(listing?'在售数量':'样本数')+'</span><b></b><small hidden></small></output></div>';

  const svg=container.querySelector('svg');
  const selection=svg.querySelector('.price-selection');
  const cursor=svg.querySelector('.price-guide');
  const marker=svg.querySelector('.price-focus');
  const panel=container.querySelector('output');
  const date=panel.querySelector('time');
  const value=panel.querySelector('strong');
  const samples=panel.querySelector('b');
  const note=panel.querySelector('small');
  let index=n-1;
  let lastPointer;
  function select(i) {
    index=clamp(i,0,n-1);
    const p=days[index];
    date.textContent=p.day.replaceAll('-','/');
    value.textContent=valid(p)?money(p.price):'—';
    samples.textContent=p.samples == null ? '—' : p.samples+(listing?' 件':' 条');
    note.hidden=listing ? false : !!p.samples;
    note.textContent=listing && valid(p) ? ({wbl:'万宝楼已核验',aijx3:'爱剑三参考快照'}[p.origin] || '历史来源未知') :
      note.hidden?'':valid(p)?'沿用 '+shortDate(p.sourceDay)+' 的均价':'当日暂无有效价格';
    svg.setAttribute('aria-valuenow',index+1);
    svg.setAttribute('aria-valuetext',[date.textContent,value.textContent,samples.textContent,note.textContent].join(' '));
    const horizontal=valid(p)?'M'+left+' '+y(p.price)+'H'+right:'';
    cursor.setAttribute('d','M'+x(index)+' '+top+'V'+bottom+horizontal);
    marker.style.display=valid(p)?'':'none';
    marker.setAttribute('cx',x(index));
    if (valid(p)) marker.setAttribute('cy',y(p.price));
  }
  function show(i, pointer) {
    if (panel.hidden || i!==index) select(i);
    panel.hidden=false;
    selection.setAttribute('visibility','visible');
    lastPointer=pointer;
    const p=days[index];
    const bounds=svg.getBoundingClientRect();
    const px=pointer ? pointer.x-bounds.left : x(index)*bounds.width/width;
    const py=pointer ? pointer.y-bounds.top : (valid(p)?y(p.price):height/2)*bounds.height/height;
    positionPopover(panel, bounds, px, py);
  }
  function hide() {
    panel.hidden=true;
    selection.setAttribute('visibility','hidden');
    lastPointer=null;
  }
  function follow(pointer) {
    const b=svg.getBoundingClientRect();
    if (pointer.x<b.left || pointer.x>b.right || pointer.y<b.top || pointer.y>b.bottom) return hide();
    const px=(pointer.x-b.left)*width/b.width;
    show(clamp(Math.round((px-left)/(right-left)*(n-1)),0,n-1),pointer);
  }
  svg.onpointerenter=svg.onpointermove=svg.onpointerdown=e=>follow({x:e.clientX,y:e.clientY});
  svg.onpointerleave=svg.onpointercancel=svg.onblur=hide;
  svg.onfocus=()=>{ if (svg.matches(':focus-visible') && !lastPointer) show(index); };
  svg.onkeydown=e=>{
    const move={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:n-1};
    if (!Object.hasOwn(move,e.key)) return;
    e.preventDefault();
    show(move[e.key]);
  };
  // 后台挂牌详情可能在用户查看曲线时返回。重绘后按同一鼠标位置重新命中。
  svg.readPosition=()=>panel.hidden?null:{point:lastPointer,index,focused:document.activeElement===svg};
  select(index);
  if (previous) {
    if (previous.focused) svg.focus({preventScroll:true});
    if (previous.point) follow(previous.point);
    else if (previous.focused) show(previous.index);
  }
}
