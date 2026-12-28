/* Масштабирование, подписи и карточки адаптированы из Wish Map (MIT). */
function createMap({ color, ring, choose, openGroup, preview, note, layoutGroups, groupName, isDate, parent }) {
  const box = document.getElementById('canvas');
  const svg = d3.select('#map');
  const layer = svg.append('g');
  const edges = layer.append('g');
  const clip = svg.append('defs').append('clipPath').attr('id','link-clip')
    .append('path').attr('clip-rule','evenodd');
  const connectors = layer.append('g').attr('class','subpage-links').attr('clip-path','url(#link-clip)');
  const dots = layer.append('g');
  const labels = svg.append('g').attr('id', 'labels');
  const tooltip = document.getElementById('tooltip');
  const notes = d3.select('#notes');
  const target = d3.select(box);
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const layouts = new Map();
  let source, visiblePages = new Set(), moving = false;
  let groups = [], points = [], selected, activeGroup, mode, transform = d3.zoomIdentity;
  let positions = new Map(), near = new Set(), spacing = 10;
  let width, height, frame, branch, hovered;
  const zoom = d3.zoom().scaleExtent([0.75, 80])
    .filter(e => !e.target.closest('.zoom, #empty') && (!e.ctrlKey || e.type === 'wheel') && !e.button)
    .on('zoom', e => {
      transform = e.transform;
      layer.attr('transform', transform);
      tooltip.hidden = true;
      if (!frame) frame = requestAnimationFrame(decorate);
    });
  target.call(zoom).on('dblclick.zoom', null);
  const move = t => {
    target.interrupt();
    if (reduced.matches || (t.x === transform.x && t.y === transform.y && t.k === transform.k)) {
      target.call(zoom.transform,t);
    } else {
      target.transition().duration(moving ? 650 : 350).call(zoom.transform,t);
    }
  };
  document.getElementById('plus').onclick = () => {
    if (!points.length) return;
    const [x,y] = transform.invert([width/2,height/2]);
    const nearest = d3.least(points.filter(d => !faded(d)),d => Math.hypot(d.x-x,d.y-y));
    if (!nearest) return;
    const k = Math.min(80,transform.k * 1.6);
    move(d3.zoomIdentity.translate(width/2,height/2).scale(k).translate(-nearest.x,-nearest.y));
  };
  document.getElementById('minus').onclick = () => target.transition().duration(reduced.matches ? 0 : 350).call(zoom.scaleBy, 1 / 1.6);
  document.getElementById('reset').onclick = () => branch ? focus([...visiblePages].map(p=>p.id)) : move(d3.zoomIdentity);

  function show(e, d) {
    if (e.buttons || e.pointerType === 'touch') return;
    if (tooltip.hidden || tooltip.dataset.id !== String(d.p.id)) {
      tooltip.dataset.id = d.p.id;
      tooltip.innerHTML = preview(d.p);
      tooltip.hidden = false;
    }
    const [x,y] = d3.pointer(e, box);
    tooltip.style.left = Math.max(4, Math.min(x + 14, width - tooltip.offsetWidth - 5)) + 'px';
    tooltip.style.top = Math.max(4, y + tooltip.offsetHeight + 20 < height ? y + 14 : y - tooltip.offsetHeight - 14) + 'px';
  }

  function highlight(id) {
    hovered = positions.get(id);
    if (branch) dots.selectAll('circle').classed('highlight',d => d === hovered);
    lineOpacity();
  }

  function bind(selection) {
    selection.on('pointermove', show).on('pointerenter', (e,d) => highlight(d.p.id))
      .on('pointerleave', () => { tooltip.hidden = true; highlight(null); })
      .on('click', (e, d) => { if (!e.defaultPrevented) choose(d.p.id); });
  }

  // Подтемы занимают соседние секторы. Силовая модель сближает схожие
  // страницы и раздвигает точки с учётом их размера.
  function scatter(g, index, step) {
    const random = d3.randomLcg(17 + index);
    const n = g.items.length;
    const subgroups = d3.groups(g.items, p => p.sub);
    const angle = index * 2.4;
    let offset = 0;
    g.points = [];
    for (const [, list] of subgroups) {
      const sector = (offset + list.length / 2) / n;
      const span = Math.sqrt(list.length/n);
      for (const p of list) {
        const a = angle + 2 * Math.PI * sector;
        const b = random() * Math.PI * 2;
        const dist = Math.sqrt(random()) * 0.48 * span;
        const spread = g.items.length === list.length ? 0 : 0.22;
        const x = g.x + g.w * (Math.cos(a) * spread + Math.cos(b) * dist);
        const y = g.y + g.h * (Math.sin(a) * spread + Math.sin(b) * dist);
        const r = Math.min(12, step * (0.18 + Math.log2(p.links+1) * 0.046));
        g.points.push({ p, tx:x, ty:y, x, y, r, dx:step, dy:step });
      }
      offset += list.length;
    }
  }

  const distance = (a,b) => Math.hypot(a.x-b.x,a.y-b.y);

  function linkParents() {
    for (const d of points) {
      d.children = [];
      const up = positions.get(parent(d.p)?.id);
      // В режиме тем вся ветка остаётся рядом. Даты, статусы и типы разделять по значению.
      if (up && (mode === 'topic' || groupName(up.p,mode) === groupName(d.p,mode))) d.up = up;
    }
    for (const d of points) {
      if (d.up) d.up.children.push(d);
      d.root = d;
      while (d.root.up) d.root = d.root.up;
      if (mode === 'topic' && d.p.topic !== d.root.p.topic) {
        d.x = d.tx = d.root.tx;
        d.y = d.ty = d.root.ty;
      }
    }
  }

  // Использовать места из обычной раскладки, не резервируя пустую область вокруг ветки.
  function placeFamilies(list) {
    const families = d3.groups(list,d => d.root).filter(([,items]) => items.length > 1)
      .sort((a,b) => b[1].length-a[1].length);
    if (!families.length) return;
    const slots = list.map(d => ({x:d.x,y:d.y,owner:d}));
    const free = new Set(slots);
    function place(d,slot) {
      d.x = slot.x;
      d.y = slot.y;
      free.delete(slot);
    }
    for (const [main,items] of families) {
      // Выбрать ближайший компактный участок, в котором нет уже размещённых веток.
      const candidates = [...free].sort((a,b) => distance(a,main)-distance(b,main));
      let best = Infinity, block;
      for (const center of candidates.slice(0,24)) {
        const nearest = candidates.map(s => ({s,r:distance(s,center)}))
          .sort((a,b) => a.r-b.r).slice(0,items.length);
        const radius = nearest.at(-1).r;
        const occupied = slots.some(s => !free.has(s) && distance(s,center) < radius);
        const score = radius * (occupied ? 3 : 1) + .22 * distance(center,main);
        if (score < best) {
          best = score;
          block = new Set(nearest.map(n => n.s));
        }
      }
      function assign(d) {
        const slot = d.up ? d3.least(block,s => distance(s,d.up)) : block.values().next().value;
        place(d,slot);
        block.delete(slot);
        d.children.sort((a,b) => b.children.length-a.children.length).forEach(assign);
      }
      assign(main);
    }
    // Не трогать одиночные страницы, если их место свободно.
    const displaced = [];
    for (const slot of slots) {
      const d = slot.owner;
      if (d.up || d.children.length) continue;
      if (free.has(slot)) free.delete(slot);
      else displaced.push(d);
    }
    for (const d of displaced) place(d,d3.least(free,s => distance(s,d)));
  }

  function relax(step, left, top, bottom) {
    linkParents();
    const links = [];
    for (const d of points) {
      for (const id of d.p.similar) {
        const other = positions.get(id);
        if (other && groupName(other.root.p,mode) === groupName(d.root.p,mode) && other.p.sub === d.p.sub) {
          links.push({ source:d, target:other });
        }
      }
    }
    const collision = d3.forceCollide(d => Math.max(step * .39, d.r + step * .12)).iterations(2);
    const model = d3.forceSimulation(points)
      .force('x',d3.forceX(d => d.tx).strength(.16))
      .force('y',d3.forceY(d => d.ty).strength(.16))
      .force('links',d3.forceLink(links).distance(step).strength(.08))
      .force('collision',collision)
      .stop();
    model.tick(points.length > 700 ? 42 : 60);
    // Устранить наложения до обмена местами и после смены радиусов на этих местах.
    model.force('x',null).force('y',null).force('links',null).velocityDecay(.45);
    function separate() {
      for (const d of points) d.vx = d.vy = 0;
      model.tick(9);
    }
    separate();
    for (const list of d3.group(points,d => groupName(d.root.p,mode)).values()) placeFamilies(list);
    separate();
    const [x0,x1] = d3.extent(points,d => d.x), [y0,y1] = d3.extent(points,d => d.y);
    const sx = Math.min(1.05, (width-left-20) / (x1-x0 || 1));
    const sy = Math.min(1.05, (height-top-bottom) / (y1-y0 || 1));
    const scale = Math.min(sx,sy);
    for (const d of points) {
      d.x = (d.x-(x0+x1)/2)*sx + (width+left-20)/2;
      d.y = (d.y-(y0+y1)/2)*sy + (height+top-bottom)/2;
      d.r = Math.max(1.15,d.r*scale);
      d.dx = d.dy = step * scale;
    }
    for (const g of groups) {
      g.x = d3.mean(g.points,d => d.x);
      g.y = d3.mean(g.points,d => d.y);
      g.subs = d3.groups(g.points,d => d.p.sub).map(([name,list]) => ({
        name, x:d3.mean(list,d => d.x), y:d3.mean(list,d => d.y), items:list.map(d => d.p)
      })).sort((a,b) => b.items.length-a.items.length);
    }
  }

  // Годы идут по строкам от новых к старым. Крупным группам выделяется больше места.
  function tileYears(root, x0, y0, x1, y1) {
    const rows = [];
    const columns = Math.max(2, Math.round(Math.sqrt(root.children.length * (x1-x0)/(y1-y0))));
    let remaining = root.children;
    while (remaining.length) {
      const count = remaining[0].value > root.value * .2 ? 2 : columns;
      const n = Math.ceil(remaining.length / Math.ceil(remaining.length / count));
      const children = remaining.slice(0,n);
      rows.push({children, value:d3.sum(children,d => d.value)});
      remaining = remaining.slice(n);
    }
    d3.treemapSlice({children:rows, value:root.value},x0,y0,x1,y1);
    for (const row of rows) d3.treemapDice(row,row.x0,row.y0,row.x1,row.y1);
  }

  function layout() {
    if (width !== box.clientWidth || height !== box.clientHeight) layouts.clear();
    width = box.clientWidth;
    height = box.clientHeight;
    if (!width || !height || !mode) return;
    if (layouts.has(mode)) {
      ({groups, points, positions, spacing} = layouts.get(mode));
      return;
    }
    groups = layoutGroups(source,mode);
    const small = width < 600;
    const left = small ? 32 : 46;
    const top = small ? 12 : 54;
    const bottom = isDate(mode) && width < 670 ? 60 : 42;
    const count = d3.sum(groups,g => g.items.length);
    const step = Math.min(38, Math.sqrt((width-left-20)*(height-top-bottom)/count) * .86);
    const root = d3.hierarchy({ children: groups }).sum(g => g.items ? Math.pow(g.items.length, 0.77) + (isDate(mode) ? 7 : 2) : 0);
    if (!isDate(mode)) root.sort((a,b) => b.value - a.value);
    d3.treemap().tile(isDate(mode) ? tileYears : d3.treemapBinary).size([width - left - 12, Math.max(100, height - top - 35)])
      .paddingInner(small ? 5 : 12)(root);
    root.leaves().forEach(({ data: g, x0, x1, y0, y1 }, i) => {
      Object.assign(g, { x: left + (x0+x1)/2, y: top + (y0+y1)/2, w: x1-x0, h: y1-y0 });
      scatter(g,i,step);
    });
    points = groups.flatMap(g => g.points);
    positions = new Map(points.map(d => [d.p.id, d]));
    relax(step,left,top,bottom);
    for (const d of points) if (d.up) d.bends = route(d.up,d);
    spacing = step * Math.min(1, points[0].dx / step);
    layouts.set(mode,{groups, points, positions, spacing});
  }

  const faded = d => !visiblePages.has(d.p) || (selected ? d.p !== selected && !near.has(d.p.id) :
    !!activeGroup && activeGroup !== groupName(d.p,mode));

  const radius = (d,k) => branch ? Math.min(d.r, (d.p === branch ? 16 : 10) / k ** .75,
    (width < 560 ? (d.p === branch ? 15 : 10) : 32)/k) : Math.min(d.r, 13 / k ** .75);
  // Линии строятся по готовой раскладке. Если прямая задевает кружок,
  // искать короткий путь через просветы вокруг ближайших препятствий.
  function route(a,b) {
    const gap = a.dx * .065;
    const pad = a.dx * 1.5;
    const nearby = points.filter(o =>
      o.x > Math.min(a.x,b.x)-pad && o.x < Math.max(a.x,b.x)+pad &&
      o.y > Math.min(a.y,b.y)-pad && o.y < Math.max(a.y,b.y)+pad);
    function clear(p,q) {
      const dx = q.x-p.x, dy = q.y-p.y;
      return nearby.every(o => {
        if (o === p || o === q) return true;
        const t = Math.max(0,Math.min(1,((o.x-p.x)*dx+(o.y-p.y)*dy)/(dx*dx+dy*dy)));
        return (p.x+t*dx-o.x)**2 + (p.y+t*dy-o.y)**2 > (o.r+gap)**2;
      });
    }
    if (clear(a,b)) return [];
    const candidates = new Set();
    for (const o of nearby) {
      if (o === a || o === b || distance(a,o)+distance(o,b) > distance(a,b)+pad) continue;
      const r = o.r + gap*1.6;
      for (let i=0; i<12; i++) {
        const angle = i*Math.PI/6;
        const x = o.x+r*Math.cos(angle), y = o.y+r*Math.sin(angle);
        if (nearby.every(n => (x-n.x)**2+(y-n.y)**2 > (n.r+gap)**2)) {
          candidates.add({x,y,cost:Infinity,remaining:Math.hypot(x-b.x,y-b.y)});
        }
      }
    }
    // A* с небольшим штрафом за каждый дополнительный поворот.
    let from = a, cost = 0;
    while (candidates.size) {
      for (const via of candidates) {
        const next = cost + distance(from,via) + gap;
        if (next < via.cost && clear(from,via)) {
          via.cost = next;
          via.prev = from;
        }
      }
      from = d3.least(candidates,v => v.cost+v.remaining);
      cost = from.cost;
      if (!Number.isFinite(cost)) break;
      candidates.delete(from);
      if (clear(from,b)) {
        const path = [];
        for (let v=from; v!==a; v=v.prev) path.unshift({x:v.x,y:v.y});
        return path;
      }
    }
    return null;
  }

  function lineOpacity() {
    const reveal = branch ? 1 : Math.min(1,Math.max(0,(transform.k-1.6)/1.8));
    connectors.selectAll('path').attr('opacity',d => {
      if (hovered === d) return 1;
      if (d.root.children.length > 10 && distance(d,d.up) > d.dx*1.6) return branch ? .23 : 0;
      if (hovered === d.up) return .85;
      return reveal * (branch ? .74 : .48);
    });
  }

  function linePath(d,k) {
    const a = d.up;
    function end(p,q) {
      const ratio = (radius(p,k)+.6/k)/distance(p,q);
      return [p.x+(q.x-p.x)*ratio,p.y+(q.y-p.y)*ratio];
    }
    const via = d.bends.map(o => [o.x,o.y]);
    return 'M'+[end(a,d.bends[0] || d),...via,end(d,d.bends.at(-1) || a)].join('L');
  }
  function draw(reposition = false, animate = false) {
    hovered = null;
    near = new Set(selected ? points.filter(d => visiblePages.has(d.p) && selected.similar.includes(d.p.id)).map(d => d.p.id) : []);
    const start = positions.get(selected?.id);
    const neighbors = start ? points.filter(d => near.has(d.p.id)) : [];
    connectors.selectAll('path').data(points.filter(d => d.bends && !faded(d) && !faded(d.up) && !selected))
      .join('path').attr('stroke',d => color(d.up.p));
    edges.selectAll('line').data(neighbors).join('line').attr('class','edge')
      .attr('x1', start?.x ?? 0).attr('y1', start?.y ?? 0).attr('x2',d => d.x).attr('y2',d => d.y);
    const selection = dots.selectAll('circle').data(points,d => d.p.id).join(enter =>
      enter.append('circle').attr('class',d => 'dot ' + ring(d.p)).attr('fill',d => color(d.p))
        .attr('cx',d => d.x).attr('cy',d => d.y))
      .classed('selected',d => d === start || d.p === branch).classed('near',d => near.has(d.p.id))
      .classed('highlight',false)
      .classed('filtered', d => !visiblePages.has(d.p))
      .classed('dim',faded);
    bind(selection);
    selection.filter(d => d === start || d.p === branch).raise();
    tooltip.hidden = true;
    if (reposition) {
      selection.interrupt('layout');
      dots.interrupt('layout');
      moving = animate && !reduced.matches;
      labels.classed('moving',moving);
      if (moving) {
        // Начинать от текущих координат, в том числе при быстром переключении.
        const transition = dots.transition('layout').duration(900).ease(d3.easeCubicInOut);
        selection.transition(transition).attr('cx',d => d.x).attr('cy',d => d.y);
        transition.on('end',() => {
          moving = false;
          decorate();
          labels.classed('moving',false);
        });
      } else {
        selection.attr('cx',d => d.x).attr('cy',d => d.y);
      }
    }
    decorate();
  }

  const measure = document.createElement('canvas').getContext('2d');
  const fontFamily = getComputedStyle(box).fontFamily;
  const titleLayout = new Map();
  function wrapTitle(title,fs,weight,limit) {
    const key = [fs,weight,limit,title].join(':');
    if (titleLayout.has(key)) return titleLayout.get(key);
    measure.font = weight+' '+fs+'px '+fontFamily;
    const widthOf = s => measure.measureText(s).width;
    const lines = [];
    let line = '';
    function append(part) {
      if (line && widthOf(line+part)>limit) {
        lines.push(line);
        line = '';
      }
      line += part;
    }
    for (const part of title.split(/(?<=[ /])/u)) {
      if (widthOf(part)>limit) Array.from(part).forEach(append);
      else append(part);
    }
    lines.push(line);
    const result = {lines,w:Math.max(...lines.map(widthOf))+9,h:lines.length*(fs+3)+4};
    titleLayout.set(key,result);
    return result;
  }

  function decorate() {
    frame = null;
    const k = transform.k;
    const cards = !branch && !moving && spacing * k >= 147;
    const screen = d => ({ x: transform.applyX(d.x), y: transform.applyY(d.y) });
    const inView = ({x,y}, pad) => x > -pad && x < width + pad && y > -pad && y < height + pad;
    document.getElementById('hint').hidden = cards || k > 1.5 || visiblePages.size < 45;
    const legend = document.getElementById('legend');
    legend.hidden = cards || !visiblePages.size || !!branch;
    dots.selectAll('circle').attr('r', d => radius(d,k));
    connectors.style('visibility',moving ? 'hidden' : null).selectAll('path').attr('d',d => linePath(d,k));
    lineOpacity();
    notes.property('hidden', !cards);
    layer.style('visibility', cards ? 'hidden' : null);
    edges.style('visibility', moving ? 'hidden' : null);
    if (moving) return;
    labels.selectAll('*').remove();
    if (cards) {
      const visible = points.filter(d => inView(screen(d), Math.max(d.dx,d.dy) * k));
      const visibleNotes = notes.selectAll('.note').data(visible,d => d.p.id).join('div').attr('class',d => 'note ' + ring(d.p))
        .style('--color', d => color(d.p)).classed('selected', d => d.p === selected)
        .classed('dim', faded).classed('filtered',d => !visiblePages.has(d.p));
      visibleNotes.each(function(d) {
        const size = Math.min(d.dx * 0.61, d.dy) * k;
        const w = Math.min(size, 300), h = Math.min(size * 0.65, 195);
        const {x,y} = screen(d);
        this.style.cssText = '--color:' + color(d.p) + ';width:' + w + 'px;height:' + h +
          'px;transform:translate(' + (x-w/2) + 'px,' + (y-h/2) + 'px)';
        const lines = Math.floor((h - 15) / 15);
        if (this.dataset.lines !== String(lines)) {
          this.dataset.lines = lines;
          this.innerHTML = note(d.p, lines);
        }
      });
      bind(visibleNotes);
      return;
    }
    const controls = box.querySelector('.zoom');
    const labelBottom = (legend.hidden ? height : legend.offsetTop) - 4;
    const boxes = [{x:controls.offsetLeft+controls.offsetWidth/2, y:controls.offsetTop+controls.offsetHeight/2,
      w:controls.offsetWidth+6,h:controls.offsetHeight+6}];
    const size = width < 500 ? 11 : width < 840 ? 13 : 15;
    function fits(x,y,w,h) {
      return !boxes.some(b => Math.abs(b.x-x) < (b.w+w)/2 && Math.abs(b.y-y) < (b.h+h)/2);
    }
    // Вырезать области подписей из слоя линий, не сдвигая ни точки, ни линии.
    const mask = d3.path();
    mask.rect(transform.invertX(0), transform.invertY(0), width/k, height/k);
    function reserve(x,y,w,h) {
      boxes.push({x,y,w,h});
      mask.rect(transform.invertX(x-w/2),transform.invertY(y-h/2),w/k,h/k);
    }
    function caption(group) {
      if (!group.items.some(p => visiblePages.has(p))) return;
      const {x,y} = screen(group);
      if (!inView({x,y}, 10)) return;
      const name = group.name;
      let lines = [name];
      if (name.length > 16) {
        const split = name.split(' ').slice(0,-1).map((_,i) => name.split(' ').slice(0,i+1).join(' ').length)
          .sort((a,b) => Math.abs(a-name.length/2) - Math.abs(b-name.length/2))[0];
        if (split) lines = [name.slice(0,split), name.slice(split+1)];
      }
      const w = Math.max(...lines.map(l => l.length)) * size * 0.59 + 8;
      const h = size * 1.12 * lines.length + 4;
      const cx = Math.max(w/2+3, Math.min(width-w/2-3, x));
      const base = y - (group.items.length < 4 ? (isDate(mode) ? size : 25) : 0);
      const cy = [0,-h,h,-1.6*h,1.6*h].map(dy => Math.max(h/2, Math.min(height-h/2,base+dy)))
        .find(y => fits(cx,y,w,h));
      if (cy === undefined) return;
      reserve(cx,cy,w,h);
      const t = labels.append('text').attr('font-size',size).attr('class','group-title')
        .style('fill', mode === 'topic' ? d3.color(color(group.items[0])).darker(.6) : null)
        .on('click',e => { if (!e.defaultPrevented) openGroup(group.name); });
      lines.forEach((line,i) => t.append('tspan').attr('x',cx)
        .attr('y',cy + ((i-(lines.length-1)/2)*1.12+0.33)*size).text(line));
    }

    // Подпись отображается целиком. Если места мало, она появится при приближении.
    function pageCaption(d) {
      const {x,y} = screen(d);
      if (!inView({x,y},0)) return;
      const main = d.p === branch;
      const small = width < 560;
      const fs = branch ? (main ? (small ? 13 : 17) : (small ? 11 : 13)) : 12;
      const maxWidth = small ? Math.min(width-20,main ? 180 : 137) : (main ? 280 : 220);
      const {lines,w,h} = wrapTitle(d.p.title,fs,main ? 700 : branch ? 500 : 600,maxWidth);
      const gap = radius(d,k)*k + 5;
      const vertical = branch && !main && y < screen(positions.get(branch.id)).y-5 ? -1 : 1;
      const side = x < width/2 ? -1 : 1;
      const offsets = [[0,vertical],[side,0],[-side,0],[0,-vertical]];
      if (!branch) offsets.unshift([1,0]);
      for (const [dx,dy] of offsets) {
        const cx = Math.max(w/2+3, Math.min(width-w/2-3, x+dx*(gap+w/2)));
        const cy = y+dy*(gap+h/2);
        if (cy-h/2<3 || cy+h/2>labelBottom || !fits(cx,cy,w,h)) continue;
        reserve(cx,cy,w,h);
        const text = labels.append('text').datum(d)
          .attr('class',main ? 'branch-title branch-root' : branch ? 'branch-title' : 'page-title')
          .attr('font-size',fs).attr('data-page',d.p.id).attr('aria-label',d.p.title)
          .on('pointerenter',()=>highlight(d.p.id)).on('pointerleave',()=>highlight(null))
          .on('click',e=>{ if (!e.defaultPrevented) choose(d.p.id); });
        lines.forEach((line,i)=>text.append('tspan').attr('x',cx)
          .attr('y',cy+(i-(lines.length-1)/2)*(fs+3)+fs*.33).text(line));
        return;
      }
    }
    if (branch || selected || visiblePages.size <= 40 || activeGroup || k >= 2.1) {
      for (const d of points) {
        if (faded(d)) continue;
        const center = screen(d);
        if (!inView(center,30)) continue;
        const diameter = 2*radius(d,k)*k+3;
        boxes.push({...center,w:diameter,h:diameter});
      }
    }
    if (branch) {
      const main = positions.get(branch.id);
      pageCaption(main);
      if (k>=2.1) points.filter(d=>d!==main && !faded(d))
        .sort((a,b)=>b.p.links-a.p.links).forEach(pageCaption);
    } else if (selected) {
      if (positions.has(selected.id)) pageCaption(positions.get(selected.id));
      for (const id of near) if (positions.has(id)) pageCaption(positions.get(id));
    } else if (visiblePages.size > 40 && k < 2.1 && !activeGroup) {
      groups.forEach(g => caption(g));
    } else if (mode === 'topic' && k < 3.6 && visiblePages.size > 70) {
      boxes.length = 0;
      groups.filter(g => !activeGroup || g.name === activeGroup).forEach(g => g.subs.forEach(s => caption(s)));
    } else {
      points.filter(d => !faded(d)).sort((a,b) => b.p.links-a.p.links).forEach(pageCaption);
    }
    clip.attr('d',mask.toString());
  }

  function focus(ids) {
    const list = ids.map(id => positions.get(id)).filter(Boolean);
    if (!list.length) return;
    const [x0,x1] = d3.extent(list, d => d.x), [y0,y1] = d3.extent(list,d => d.y);
    const k = branch ? Math.min(width < 560 ? 26 : 15, (width-105)/(x1-x0+2), (height-121)/(y1-y0+2)) :
      Math.min(7, (width-55)/(x1-x0+30), (height-60)/(y1-y0+30));
    move(d3.zoomIdentity.translate(width/2,height/2).scale(Math.max(1,k)).translate(-(x0+x1)/2,-(y0+y1)/2));
  }

  new ResizeObserver(() => {
    if (box.clientWidth && (width !== box.clientWidth || height !== box.clientHeight)) {
      layout();
      target.interrupt().call(zoom.transform, d3.zoomIdentity);
      draw(true);
      if (branch) focus([...visiblePages].map(p=>p.id));
    }
  }).observe(box);
  return {
    render(available, matches, by, page, group, animate, activeBranch) {
      branch = activeBranch;
      box.classList.toggle('branch-view',!!branch);
      const rebuild = source !== available || mode !== by || width !== box.clientWidth || height !== box.clientHeight;
      if (source !== available) {
        source = available;
        layouts.clear();
        notes.selectAll('.note').remove();
      }
      visiblePages = new Set(matches);
      selected = page;
      activeGroup = group;
      mode = by;
      if (rebuild) layout();
      draw(rebuild,animate);
    },
    focus,
    highlight,
    reset: () => move(d3.zoomIdentity),
  };
}
