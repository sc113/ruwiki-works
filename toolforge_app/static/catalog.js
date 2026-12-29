'use strict';

const tiles = [...document.querySelectorAll('.tile')];
const canvas = document.querySelector('canvas');
const ctx = canvas.getContext('2d');
const reduce = matchMedia('(prefers-reduced-motion: reduce)');
let current, frame, hovered;

function resize() {
  const ratio = Math.min(devicePixelRatio, 2);
  canvas.width = innerWidth * ratio;
  canvas.height = innerHeight * ratio;
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
}

function illuminate(tile, theme) {
  resize();
  const box = tile.getBoundingClientRect();
  const x = box.left + box.width / 2;
  const y = box.top + box.height / 2;
  const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  const wave = document.querySelector('.scene.' + theme);
  wave.animate([
    {clipPath: 'circle(0px at ' + x + 'px ' + y + 'px)'},
    {clipPath: 'circle(' + radius + 'px at ' + x + 'px ' + y + 'px)'}
  ], {duration: 740, easing: 'cubic-bezier(.15,.55,.3,1)'});

  const palette = {
    bot: ['#9bedff', '#6ca4ff', '#fff'],
    map: ['#3669dc', '#169580', '#e77b26', '#955bc4', '#d85377'],
    cards: ['#52d3ef', '#e7a4ff', '#73e6cd', '#fff']
  }[theme];
  const color = () => palette[Math.floor(Math.random() * palette.length)];
  const sparks = Array.from({length: 145}, (_, i) => {
    const horizontal = i % 2;
    const edge = i % 4 < 2 ? -.52 : .52;
    const offset = Math.random() - .5;
    const dx = (horizontal ? offset : edge) * box.width;
    const dy = (horizontal ? edge : offset) * box.height;
    return {dx, dy, life: 530 + Math.random() * 690, speed: .4 + Math.random() * 1.65,
            size: 1 + Math.random() * 3, color: color()};
  });
  const points = Array.from({length: Math.min(115, Math.ceil(innerWidth / 13))}, () => ({
    x: Math.random() * innerWidth, y: Math.random() * innerHeight,
    size: 2 + Math.random() * 5, phase: Math.random() * 6.28, color: color()
  }));
  const start = performance.now();

  function circle(x, y, radius) {
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, 2 * Math.PI);
    ctx.fill();
  }

  function draw(now) {
    const age = now - start;
    const t = age / 1000;
    ctx.clearRect(0, 0, innerWidth, innerHeight);
    for (const p of points) {
      const sway = Math.sin(t * .6 + p.phase);
      const px = p.x + 12 * sway;
      const py = p.y + 16 * Math.cos(t * .5 + p.phase);
      const visible = Math.min(1, Math.max(0, (age - Math.hypot(px - x, py - y) * .32) / 450));
      ctx.globalAlpha = visible * (.43 + .19 * sway);
      ctx.fillStyle = p.color;
      if (theme === 'bot') {
        const length = 100 + p.size * 54;
        const side = p.x < innerWidth / 2 ? 1 : -1;
        const bend = p.phase > 3 ? 1 : -1;
        const u = (t * .32 + p.phase) % 1;
        const run = k => p.x + side * length * (k - .5);
        const rise = k => p.y + bend * Math.max(0, Math.min(.25, k - .4)) * length;
        ctx.beginPath();
        for (const k of [0, .4, .65, 1]) ctx.lineTo(run(k), rise(k));
        ctx.strokeStyle = '#9dd6ff52';
        ctx.stroke();
        circle(run(u), rise(u), p.size * .37);
      } else if (theme === 'cards') {
        ctx.save();
        ctx.translate(px, py);
        ctx.rotate(sway * .35);
        ctx.strokeStyle = p.color;
        ctx.beginPath();
        ctx.roundRect(-p.size * 2, -p.size * 2.5, p.size * 4, p.size * 5, p.size * .6);
        ctx.stroke();
        ctx.restore();
      } else {
        ctx.beginPath();
        for (const q of points) {
          if (q.x >= p.x || Math.abs(q.x - p.x) > 160 || Math.abs(q.y - p.y) > 110) continue;
          ctx.moveTo(px, py);
          ctx.lineTo(q.x + 12 * Math.sin(t * .6 + q.phase), q.y + 16 * Math.cos(t * .5 + q.phase));
        }
        ctx.strokeStyle = '#799cca9c';
        ctx.stroke();
        circle(px, py, p.size);
      }
    }
    for (const p of sparks) {
      const k = age / p.life;
      if (k >= 1) continue;
      const distance = 1 + p.speed * (1 - (1 - k) ** 2);
      ctx.globalAlpha = (1 - k) ** 1.6;
      ctx.fillStyle = p.color;
      circle(x + distance * p.dx, y + distance * p.dy, p.size);
    }
    ctx.globalAlpha = 1;
    frame = requestAnimationFrame(draw);
  }
  frame = requestAnimationFrame(draw);
}

function activate(tile) {
  if (current === tile) return;
  cancelAnimationFrame(frame);
  ctx.clearRect(0, 0, innerWidth, innerHeight);
  current?.classList.remove('active');
  document.querySelector('.scene.active')?.classList.remove('active');
  current = tile;
  const theme = tile?.dataset.theme;
  document.body.dataset.theme = theme || '';
  if (!tile) return;
  tile.classList.add('active');
  document.querySelector('.scene.' + theme).classList.add('active');
  if (!reduce.matches) illuminate(tile, theme);
}

for (const tile of tiles) {
  tile.addEventListener('pointerenter', event => {
    if (event.pointerType !== 'touch') activate(hovered = tile);
  });
  tile.addEventListener('pointerleave', () => {
    hovered = null;
    activate(document.querySelector('.tile:focus-visible'));
  });
  tile.addEventListener('focus', () => {
    if (tile.matches(':focus-visible')) activate(tile);
  });
  tile.addEventListener('blur', () => activate(hovered));
}
window.addEventListener('resize', resize);
window.addEventListener('pagehide', () => activate(hovered = null));
reduce.addEventListener('change', () => {
  const tile = current;
  activate(null);
  activate(tile);
});
