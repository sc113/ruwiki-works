// Проверка автономного файла в установленном Chrome, без обращения к Википедии.
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const { chromium } = require('playwright-core');

const file = path.join(__dirname, 'Карта правил.html');
const rings = [
  ['closed', 'rgb(0, 0, 0)', ['Отклонено', 'Историческая', 'Отменено']],
  ['pending', 'rgb(0, 132, 64)', ['В разработке', 'Обсуждается']],
  ['outdated', 'rgb(190, 52, 42)', ['Устарело', 'Нужно обновить']],
];

const inactive = p => ['Устарело','Нужно обновить','Отменено','Историческая','Отклонено'].includes(p.status);

async function checkHideOld(page, pages) {
  const excluded = new Set(pages.filter(inactive).map(p => p.id));
  const kept = pages.filter(p => !excluded.has(p.id));
  const toggle = page.getByRole('checkbox',{name:'Скрыть неактуальные',exact:true});
  const hint = page.locator('#inactiveHint');
  await toggle.hover();
  assert.ok(await hint.isVisible());
  const labels = (await hint.innerText()).toLowerCase();
  for (const status of ['устарело','нужно обновить','отменено','историческая','отклонено']) {
    assert.ok(labels.includes(status));
  }
  await page.locator('#q').hover();
  assert.ok(await hint.isHidden());
  await page.selectOption('#status','old');
  await toggle.check();
  assert.equal(await page.inputValue('#status'),'');
  assert.equal(await page.locator('.dot').count(),kept.length);
  assert.equal(await page.locator('.dot.dim').count(),0);
  assert.match(page.url(),/hideOld=1/);
  await page.reload();
  assert.ok(await toggle.isChecked());
  const shown = await page.locator('.dot').evaluateAll(nodes => nodes.map(d => d.__data__.p.id));
  assert.deepEqual(new Set(shown),new Set(kept.map(p => p.id)));
  assert.ok(await page.locator('#legendClosed').isHidden());
  assert.ok(await page.locator('#legendOutdated').isHidden());
  assert.equal(await page.locator('.dot.closed, .dot.outdated').count(),0);
  assert.equal(await page.locator('#status option:not([hidden])').filter({hasText:'Отклонено'}).count(),0);
  assert.ok(await page.locator('[data-quick="old"]').isHidden());
  await page.click('[data-projects]');
  assert.equal(await page.locator('#panel .row').count(),kept.filter(p => p.ns === 104).length);
  await page.selectOption('#kind','');

  const linked = kept.find(p => p.similar.some(id => excluded.has(id)));
  if (linked) {
    await page.goto(pathToFileURL(file).href + '#hideOld=1&page=' + linked.id);
    await page.locator('#panel .primary').waitFor();
    const ids = await page.locator('#panel [data-id]').evaluateAll(nodes => nodes.map(d => +d.dataset.id));
    assert.deepEqual(ids,linked.similar.filter(id => !excluded.has(id)));
  }
  await page.click('[data-view=list]');
  assert.equal(await page.locator('#sheet .row').count(),kept.length);
  const download = page.waitForEvent('download');
  await page.click('#export');
  const rows = (await fs.readFile(await (await download).path(),'utf8')).split('\r\n').slice(1);
  assert.equal(rows.length,kept.length);
  assert.ok(rows.every(row => !/;"(?:Устарело|Нужно обновить|Отменено|Историческая|Отклонено)";/.test(row)));
  await page.click('[data-view=stats]');
  const statuses = await page.locator('[data-key=status]').evaluateAll(nodes => nodes.map(d => d.dataset.only));
  assert.deepEqual(new Set(statuses),new Set(kept.map(p => p.status)));
  await page.click('[data-view=map]');
  await toggle.uncheck();
  assert.equal(await page.locator('.dot').count(),pages.length);
  for (const status of ['Историческая','Отклонено','closed']) {
    await page.selectOption('#status',status);
    await toggle.check();
    assert.equal(await page.inputValue('#status'),'');
    assert.equal(await page.locator('.dot:not(.dim)').count(),kept.length);
    await toggle.uncheck();
  }
  await page.selectOption('#status','Отменено');
  await page.locator('#panel .row').first().click();
  await toggle.check();
  assert.equal(await page.locator('.dot.selected').count(),0);
  await page.click('#clear');
  assert.ok(!await toggle.isChecked());
  assert.equal(await page.locator('.dot').count(),pages.length);
}

async function checkHideSubpages(page,pages) {
  const toggle = page.getByRole('checkbox',{name:'Скрыть подстраницы',exact:true});
  const children = pages.filter(p => pages.some(parent =>
    parent.ns === p.ns && p.title.startsWith(parent.title+'/')));
  const kept = pages.filter(p => !children.includes(p));
  const checkDots = async expected => {
    const ids = await page.locator('.dot').evaluateAll(nodes => nodes.map(n => n.__data__.p.id));
    assert.deepEqual(new Set(ids),new Set(expected.map(p => p.id)));
    assert.equal(await page.locator('.subpage-links path').count(),0);
  };
  await page.goto(pathToFileURL(file).href+'#page='+children[0].id);
  await toggle.check();
  assert.equal(await page.locator('.dot.selected').count(),0);
  assert.match(page.url(),/hideSubpages=1/);
  await page.reload();
  assert.ok(await toggle.isChecked());
  await checkDots(kept);
  await page.check('#hideOld');
  await checkDots(kept.filter(p => !inactive(p)));
  await page.uncheck('#hideOld');
  await page.click('[data-view=list]');
  assert.equal(await page.locator('#sheet .row').count(),kept.length);
  const download = page.waitForEvent('download');
  await page.click('#export');
  const csv = await fs.readFile(await (await download).path(),'utf8');
  assert.equal(csv.split('\r\n').length,kept.length+1);
  await page.click('[data-view=map]');
  await page.click('[data-projects]');
  assert.equal(await page.locator('#panel .row').count(),kept.filter(p => p.ns === 104).length);
  await page.click('#clear');
  assert.ok(!await toggle.isChecked());
  assert.equal(await page.locator('.dot').count(),pages.length);
}

async function checkSearchLinks(page, pages) {
  const discord = pages.find(p => p.title === 'Discord');
  assert.ok(discord?.similar.length);
  const expected = discord.similar.map(id => pages.find(p => p.id === id));
  const checkLinks = async related => {
    const ids = related.map(p => p.id);
    const panel = await page.locator('#panel [data-id]').evaluateAll(nodes => nodes.map(d => +d.dataset.id));
    assert.deepEqual(panel, ids);
    const neighbors = await page.locator('.dot.near:not(.filtered):not(.dim)').evaluateAll(nodes =>
      nodes.map(d => d.__data__.p.id));
    assert.deepEqual(new Set(neighbors), new Set(ids));
    assert.equal(await page.locator('line.edge').count(), ids.length);
  };
  await page.fill('#q','ВП:ДИСКО');
  await page.keyboard.press('Enter');
  assert.equal(await page.locator('#panel h2').innerText(), discord.title);
  assert.equal(await page.inputValue('#q'), 'ВП:ДИСКО');
  const count = await page.locator('#count').innerText();
  await checkLinks(expected);
  await page.click('[data-back]');
  assert.equal(await page.locator('line.edge').count(), 0);
  assert.equal(await page.locator('#count').innerText(), count);
  await page.click(`#panel [data-id="${discord.id}"]`);
  await checkLinks(expected);
  await page.check('#hideOld');
  await checkLinks(expected.filter(p => !inactive(p)));
  await page.click('#clear');
}

async function checkExclusions(browser) {
  const page = await browser.newPage({viewport:{width:1280,height:840},reducedMotion:'reduce'});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const url = pathToFileURL(file).href;
  await page.goto(url+'#page=22930&hideOld=1');
  const dialog = page.locator('#excludedDialog'), tree = page.locator('#excludedTree');
  const search = async text => {
    await page.fill('#excludedQuery',text);
    await page.waitForFunction(value => new URLSearchParams(location.hash.slice(1)).get('exclusions') === value,text);
  };
  await page.click('footer [data-exclusions]');
  assert.ok(await dialog.isVisible());
  assert.equal(await dialog.locator('.excluded-head a').count(),2);
  const counts = await page.evaluate(() => Object.values(window.RULESMAP.excluded).sort((a,b)=>b-a));
  assert.deepEqual(await tree.locator('.excluded-number').evaluateAll(nodes =>
    nodes.map(n => Number(n.textContent.replace(/\s/g,'')))),counts);
  assert.equal(await tree.locator('a').count(),0);
  await search('Мягкие перенаправления');
  const group = tree.locator('details details').filter({hasText:'Мягкие перенаправления'});
  assert.equal(await group.count(),1);
  assert.match(await tree.locator('summary').first().innerText(),/Служебные страницы/);
  const size = Number(await group.locator('.excluded-number').innerText());
  assert.ok(size > 0);
  while (await group.locator('.load-more').count()) await group.locator('.load-more').click();
  assert.equal(await group.locator('a').count(),size);
  assert.equal(await tree.locator('a').count(),size);
  await search('ВП:Пресса_о_Википедии');
  const annual = tree.locator('summary').filter({hasText:'Пресса о Википедии/{год}'});
  await annual.click();
  await tree.getByRole('link',{name:'Пресса о Википедии/2005',exact:true}).waitFor();
  await search('Хорошо информированный оптимист');
  const article = tree.locator('a');
  assert.equal(await article.count(),1);
  assert.equal(decodeURIComponent(await article.getAttribute('href')),
    'https://ru.wikipedia.org/wiki/Википедия:Пресса_о_Википедии/Хорошо_информированный_оптимист');
  await page.reload();
  assert.equal(await article.count(),1);
  await page.locator('#excludedQuery').press('Escape');
  await dialog.waitFor({state:'hidden'});
  assert.ok(await page.locator('#hideOld').isChecked());
  assert.ok(await page.locator('#panel .primary').isVisible());
  await page.click('#info');
  await page.click('#about [data-exclusions]');
  await search('Форум/Архив/Новости');
  await tree.locator('summary').filter({hasText:'Новости/{год}/{месяц}'}).click();
  await tree.locator('summary').filter({hasText:'2018'}).click();
  await tree.getByRole('link',{name:'Форум/Архив/Новости/2018/01',exact:true}).waitFor();
  await page.setViewportSize({width:320,height:640});
  assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth));
  await search('<img src=x>');
  assert.equal(await tree.locator('img,a').count(),0);
  await dialog.locator('button[aria-label="Закрыть"]').click();
  assert.deepEqual(errors,[]);
  await page.close();
  console.log('Реестр исключений, поиск, серии и ссылки проверены.');
}

async function checkPanel(browser) {
  const page = await browser.newPage({viewport:{width:1440,height:900}, reducedMotion:'reduce', hasTouch:true});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.setDefaultTimeout(6000);
  const url = pathToFileURL(file).href;
  await page.goto(url);
  const panel = page.locator('#panel');
  const show = page.locator('#showPanel');
  const hash = () => new URLSearchParams(new URL(page.url()).hash.slice(1));
  const escape = () => page.keyboard.press('Escape');
  const blank = (touch = false) => page.locator('#map').evaluate((map,touch) => {
    const r = map.getBoundingClientRect();
    // При касании браузер может выбрать ближайшую точку в пределах пальца.
    const offsets = touch ? [-14,-7,0,7,14] : [0];
    for (let y = Math.ceil(r.top)+16; y < r.bottom-16; y += 14) {
      for (let x = r.left+70; x < r.right-(touch ? 16 : 60); x += 16) {
        if (offsets.every(dx => offsets.every(dy => document.elementFromPoint(x+dx,y+dy) === map))) return {x,y};
      }
    }
    throw new Error('Не найдено пустое место карты');
  },touch);
  const clickBlank = async () => {
    const {x,y} = await blank();
    await page.mouse.click(x,y);
  };
  await panel.locator('[data-group]').first().click();
  const group = hash().get('group');
  assert.ok(group);
  await panel.locator('[data-id]').first().click();
  const id = hash().get('page');
  assert.ok(id);
  await panel.locator('h2').click();
  await page.click('#plus');
  const {x,y} = await blank();
  await page.mouse.move(x,y);
  await page.mouse.down();
  await page.mouse.move(x+42,y+16,{steps:5});
  await page.mouse.up();
  assert.equal(hash().get('page'),id);
  await page.click('#info');
  await escape();
  await page.locator('#about').waitFor({state:'hidden'});
  assert.equal(hash().get('page'),id);
  await escape();
  assert.equal(hash().get('page'),null);
  assert.equal(hash().get('group'),group);
  await clickBlank();
  assert.equal(hash().get('group'),null);
  assert.ok(await panel.isVisible());
  const width = (await page.locator('#map').boundingBox()).width;
  await escape();
  assert.ok(await panel.isHidden() && await show.isVisible());
  assert.ok((await page.locator('#map').boundingBox()).width > width);
  await page.keyboard.press('Enter');
  assert.ok(await panel.isVisible() && await show.isHidden());
  await page.fill('#q','ВП:ДИСКО');
  await page.keyboard.press('Enter');
  const found = hash().get('page');
  const count = await page.locator('#count').textContent();
  assert.ok(found);
  await escape();
  assert.equal(await page.inputValue('#q'),'ВП:ДИСКО');
  assert.equal(hash().get('page'),null);
  assert.equal(await page.locator('#count').textContent(),count);
  assert.ok(await panel.locator(`[data-id="${found}"]`).isVisible());
  await clickBlank();
  assert.ok(await panel.isHidden());
  await page.click('#clear');
  await clickBlank();
  assert.ok(await panel.isHidden());
  const dot = await page.locator('.dot').evaluateAll(nodes => {
    for (const node of nodes) {
      const {x,y,width,height} = node.getBoundingClientRect();
      const cx = x+width/2, cy = y+height/2;
      if (width > 8 && document.elementFromPoint(cx,cy) === node) return {x:cx,y:cy,id:node.__data__.p.id};
    }
  });
  await page.mouse.click(dot.x,dot.y);
  assert.equal(hash().get('page'),String(dot.id));
  assert.ok(await panel.isVisible());
  const tags = nodes => nodes.map(n => [n.textContent, getComputedStyle(n).color, getComputedStyle(n).backgroundColor]);
  await page.locator('.dot.selected').dispatchEvent('pointermove',{pointerType:'mouse'});
  const previewTags = await page.locator('#tooltip .tag').evaluateAll(tags);
  assert.equal(previewTags.length,2);
  assert.deepEqual(previewTags,await panel.locator('.tag').evaluateAll(tags));
  await clickBlank();
  assert.equal(hash().get('page'),null);
  await page.locator('.group-title tspan').first().click();
  assert.ok(hash().get('group'));
  await escape();
  await page.goto(url+'#branch=222');
  await page.setViewportSize({width:390,height:844});
  await panel.locator('.branch-rows').waitFor();
  const tap = async () => {
    const {x,y} = await blank(true);
    await page.touchscreen.tap(x,y);
  };
  await tap();
  assert.equal(hash().get('branch'),null);
  assert.ok(await panel.isVisible());
  await tap();
  assert.ok(await panel.isHidden());
  await show.tap();
  assert.ok(await panel.isVisible());
  assert.deepEqual(errors,[]);
  await page.close();
  console.log('Выход по Esc, щелчку и касанию, сворачивание и возврат панели проверены.');
}

async function checkDates(page, pages) {
  for (const mode of ['created','modified']) {
    const years = [...new Set(pages.map(p => p[mode]?.slice(0,4) || 'Только боты'))]
      .sort((a,b) => (Number(b)||0)-(Number(a)||0));
    await page.click(`[data-by="${mode}"]`);
    await page.waitForSelector('#labels:not(.moving) .group-title');
    assert.deepEqual(await page.locator('#panel [data-group]').evaluateAll(nodes => nodes.map(n => n.dataset.group)),years);
    assert.deepEqual(new Set(await page.locator('.group-title').allTextContents()),new Set(years));
    const year = years.find(y => pages.filter(p => p[mode]?.startsWith(y)).length > 30);
    const subset = pages.filter(p => p[mode]?.startsWith(year));
    await page.click(`#panel [data-group="${year}"]`);
    assert.equal(await page.locator('.dot:not(.dim)').count(),subset.length);
    assert.equal(await page.locator('#panel h3').count(),new Set(subset.map(p => p[mode].slice(5,7))).size);
    await page.click('#panel [data-only]');
    assert.equal(await page.inputValue('#year'),year);
    assert.equal(await page.locator('.dot:not(.filtered)').count(),subset.length);
    await page.click('[data-view=list]');
    assert.equal(await page.locator('.list-card').count(),1);
    await page.selectOption('#year','');
    assert.deepEqual(await page.locator('.list-card h2').allTextContents(),years);
    assert.equal(await page.locator('.list-card details').count(),new Set(pages.map(p => p[mode]?.slice(0,7))).size);
    const dates = await page.locator('.list-card [data-id]').evaluateAll(nodes =>
      Object.fromEntries(nodes.map(el => [el.dataset.id,el.querySelector('time').textContent])));
    for (const p of pages) assert.equal(dates[p.id],p[mode]?.split('-').reverse().join('.') || '—');
    await page.click('[data-view=stats]');
    const bars = page.locator(`[data-key="${mode}"]`);
    assert.equal(await bars.count(),years.length);
    assert.ok(await bars.evaluateAll(nodes => nodes.every(node => parseFloat(node.querySelector('u').style.width) <= 100)));
    await page.click(`[data-key="${mode}"][data-only="${year}"]`);
    assert.equal(await page.locator('#sheet [data-id]').count(),subset.length);
    await page.click('[data-view=map]');
    await page.click('#clear');
  }
  await page.click('[data-by=topic]');
  assert.ok(await page.locator('#year').isHidden());
  await page.waitForSelector('#labels:not(.moving) .group-title');
}

async function checkBotDates(page,pages) {
  const example = pages.find(p => p.modified && p.modified.slice(0,4) !== p.date.slice(0,4));
  assert.ok(example);
  await page.goto(pathToFileURL(file).href+'#page='+example.id);
  const label = page.locator('#panel [aria-describedby="editHint"]');
  const hint = page.locator('#editHint');
  assert.equal(await label.textContent(),'Последняя правка');
  assert.ok(await hint.isHidden());
  await label.hover();
  assert.ok(await hint.isVisible());
  assert.match(await hint.textContent(),/ботов не учитываются/);
  await page.mouse.move(0,0);
  assert.ok(await hint.isHidden());
  await label.focus();
  assert.ok(await hint.isVisible());
  for (const [rev,day] of [[example.modifiedRev,example.modified],[example.rev,example.date]]) {
    const link = page.locator(`#panel a[href$="oldid=${rev}"]`);
    assert.equal(await link.textContent(),day.split('-').reverse().join('.'));
  }
  const mixed = pages.find(p => p.evidence.length === 2 &&
    !p.evidence[0].startsWith('Шаблон:') && p.evidence[1].startsWith('Шаблон:'));
  await page.goto(pathToFileURL(file).href+'#page='+mixed.id);
  const sources = page.locator('#panel .sources');
  assert.deepEqual(await sources.locator('div').evaluateAll(rows => rows.map(n => n.textContent.split(' · ')[0])),
    ['Категория','Шаблон']);
  const targets = await sources.locator('a').evaluateAll(links => links.map(a =>
    decodeURIComponent(new URL(a.href).pathname).slice('/wiki/'.length).replaceAll('_',' ')));
  assert.deepEqual(targets,mixed.evidence.map(n => n.startsWith('Шаблон:') ? n : 'Категория:Википедия:'+n));
  await page.click('[data-back]');
  await page.click('[data-view=list]');
  const download = page.waitForEvent('download');
  await page.click('#export');
  const csv = await fs.readFile(await (await download).path(),'utf8');
  const row = csv.split('\r\n').find(line => line.includes('oldid='+example.modifiedRev+'"'));
  assert.ok(row.includes(example.modified) && row.includes(example.date) && row.includes('oldid='+example.rev+'"'));
  await page.click('[data-view=map]');
}

async function checkBranches(browser) {
  const page = await browser.newPage({viewport:{width:1440,height:900},reducedMotion:'reduce'});
  page.setDefaultTimeout(6000);
  const url = pathToFileURL(file).href;
  await page.goto(url);
  const positions = () => page.locator('.dot').evaluateAll(nodes =>
    nodes.map(n => [n.__data__.p.id,n.cx.baseVal.value,n.cy.baseVal.value]).sort((a,b) => a[0]-b[0]));
  const start = await positions();
  const links = page.locator('.subpage-links path');
  assert.ok(await links.evaluateAll(paths => paths.length && paths.every(p => +p.getAttribute('opacity') === 0)));
  await page.click('#plus');
  await page.click('#plus');
  await page.waitForFunction(() => document.querySelector('.subpage-links path[opacity]:not([opacity="0"])'));
  assert.deepEqual(await positions(),start);

  // Проверить весь маршрут каждой связи, включая отрезки в обход соседних точек.
  const geometry = await page.evaluate(() => {
    const dots = Array.from(document.querySelectorAll('.dot'),n => n.__data__);
    const titles = new Set(dots.map(d => d.p.ns+':'+d.p.title));
    const expected = dots.filter(d => {
      const parts = d.p.title.split('/');
      while (parts.length > 1) {
        parts.pop();
        if (titles.has(d.p.ns+':'+parts.join('/'))) return true;
      }
      return false;
    });
    const paths = [...document.querySelectorAll('.subpage-links path')];
    const crossings = [];
    for (const path of paths) {
      const child = path.__data__;
      const coords = path.getAttribute('d').slice(1).split('L').map(s => s.split(',').map(Number));
      for (let i=1; i<coords.length; i++) {
        const [x,y] = coords[i-1], dx = coords[i][0]-x, dy = coords[i][1]-y;
        for (const d of dots) {
          if (d === child || d === child.up) continue;
          const t = Math.max(0,Math.min(1,((d.x-x)*dx+(d.y-y)*dy)/(dx*dx+dy*dy)));
          if (Math.hypot(d.x-x-t*dx,d.y-y-t*dy) < d.r) crossings.push([child.p.title,d.p.title]);
        }
      }
    }
    return {expected:expected.map(d => d.p.id), actual:paths.map(p => p.__data__.p.id), crossings};
  });
  assert.deepEqual(geometry.crossings,[]);
  assert.deepEqual(geometry.actual,geometry.expected);

  const titles = new Map(await page.evaluate(() => window.RULESMAP.pages.map(p => [p.id,p.title])));
  const panel = page.locator('#panel');
  await page.goto(url+'#page=1098544');
  await panel.locator('.namespace.project').waitFor();
  assert.equal((await panel.locator('.namespace').innerText()).trim(),'Проект');
  assert.equal(await panel.locator('h2').textContent(),titles.get(1098544).replace(/^Проект:/,''));
  await page.goto(url+'#page=100015');
  await panel.locator('[data-branch="100015"]').click();
  await page.locator('.branch-root').waitFor();
  assert.equal((await panel.locator('.namespace').innerText()).trim(),'Википедия');
  const rows = panel.locator('.branch-rows [data-id]');
  const names = await rows.evaluateAll(nodes => nodes.map(n => [+n.dataset.id,n.querySelector('span').firstChild.textContent]));
  const labels = await page.locator('.branch-title').evaluateAll(nodes => nodes.map(n => [+n.dataset.page,n.textContent]));
  assert.ok(labels.length > 1);
  for (const [id,title] of names.concat(labels)) assert.equal(title,titles.get(id));
  assert.equal(await links.count(),names.length-1);
  await rows.nth(1).hover();
  assert.equal(await page.locator('.dot.highlight').count(),1);
  assert.deepEqual(await positions(),start);
  await page.goto(url+'#branch=1458896');
  await panel.locator('.branch-rows [data-id="1458889"]').waitFor();
  assert.equal(await page.locator('.dot:not(.dim)').evaluateAll(nodes =>
    new Set(nodes.map(n => n.__data__.p.topic)).size),2);
  assert.equal(await links.count(),await rows.count()-1);
  assert.deepEqual(await positions(),start);
  await page.goto(url+'#page=7820124');
  await panel.locator('[data-branch="7781912"]').waitFor();
  assert.equal(await panel.locator('.path-topic').textContent(),'Викикультура');
  assert.equal(await panel.locator('.path-sub').textContent(),'Юмор');
  assert.equal(await panel.locator('h2').textContent(),titles.get(7820124));
  await page.setViewportSize({width:390,height:844});
  await page.goto(url+'#branch=222');
  await page.locator('.branch-title[data-page="222"]').waitFor();
  assert.ok(await panel.evaluate(n => n.scrollWidth <= n.clientWidth));
  assert.equal(await links.count(),await rows.count()-1);
  await page.close();
  console.log('Расположение подстраниц, линии, полные названия и пространства имён проверены.');
}

async function check(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: 'no-preference' });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.setDefaultTimeout(6000);
  await page.goto(pathToFileURL(file).href);
  const pages = await page.evaluate(() => window.RULESMAP.pages);
  const count = selector => page.locator(selector).count();
  const click = selector => page.locator(selector).first().click();
  const positions = () => page.locator('.dot').evaluateAll(nodes =>
    nodes.map(d => [d.__data__.p.id, d.cx.baseVal.value, d.cy.baseVal.value]).sort((a,b) => a[0]-b[0]));
  const settled = () => page.waitForSelector('#labels:not(.moving) .group-title');
  const start = await positions();
  assert.equal(start.length, pages.length);
  // Снять промежуточный кадр в браузере. Время подготовки раскладки может меняться.
  await page.evaluate(() => {
    const nodes = [...document.querySelectorAll('.dot')];
    const initial = nodes.map(n => n.cx.baseVal.value);
    document.addEventListener('click',() => {
      window.layoutFrame = new Promise(resolve => {
        const deadline = performance.now() + 6000;
        function sample() {
          const moving = nodes.filter((n,i) => n.cx.baseVal.value !== initial[i] &&
            Math.abs(n.cx.baseVal.value - n.__data__.x) > .001).length;
          if (moving > nodes.length * .9 || !document.querySelector('#labels.moving') || performance.now() > deadline) resolve(moving);
          else requestAnimationFrame(sample);
        }
        requestAnimationFrame(sample);
      });
    },{capture:true,once:true});
  });
  await click('[data-by=kind]');
  assert.ok(await page.evaluate(() => window.layoutFrame) > pages.length * .9);
  await settled();
  await click('[data-by=status]');
  await page.waitForTimeout(100);
  await click('[data-by=topic]');
  await settled();
  assert.deepEqual(await positions(),start);
  await checkDates(page,pages);
  await checkBotDates(page,pages);
  const reference = pages.find(p => p.aliases.includes('СПРАВОЧНИК'));
  await page.fill('#q','ВП:СПРАВОЧНИК');
  await page.keyboard.press('Enter');
  const pathBlock = page.locator('#panel .page-path');
  assert.equal(await pathBlock.locator('.path-topic').textContent(), reference.topic);
  assert.equal(await pathBlock.locator('.path-sub').textContent(), reference.sub);
  assert.ok((await pathBlock.locator('.shortcuts li').allTextContents()).includes('ВП:СПРАВОЧНИК'));
  await click('#clear');
  await page.selectOption('#age',{label:'Более 15 лет назад'});
  const snapshot = await page.evaluate(() => window.RULESMAP.date);
  const cutoff = (Number(snapshot.slice(0,4)) - 15) + snapshot.slice(4);
  const oldIds = pages.filter(p => p.modified && p.modified < cutoff).map(p => p.id);
  const visibleIds = await page.locator('.dot:not(.filtered)').evaluateAll(nodes => nodes.map(n => n.__data__.p.id));
  assert.deepEqual(new Set(visibleIds),new Set(oldIds));
  assert.equal(new URLSearchParams(new URL(page.url()).hash.slice(1)).get('age'),'15');
  await click('#clear');
  assert.equal(await page.inputValue('#age'),'');
  await click('[data-quick="Принято"]');
  assert.deepEqual(await positions(),start);
  assert.equal(await count('.dot:not(.dim)'), pages.filter(p => p.status === 'Принято').length);
  await click('#clear');

  for (const [key,stroke,statuses] of rings) {
    const n = pages.filter(p => statuses.includes(p.status)).length;
    await page.selectOption('#status',key);
    assert.equal(await count('.dot:not(.filtered)'),n);
    assert.equal(await count('.dot.' + key + ':not(.filtered)'),n);
    await click('#panel .row');
    if (!await count('.dot.selected')) await click('#panel .row[data-id]');
    const style = await page.locator('.dot.selected').evaluate(el =>
      [getComputedStyle(el).fill,getComputedStyle(el).stroke]);
    assert.deepEqual(style,['none',stroke]);
    await click('#clear');
  }
  const nav = pages.filter(p => p.kind === 'Страница значений');
  await page.selectOption('#topic','documents');
  assert.equal(await count('.dot:not(.filtered)'),pages.length - nav.length);
  await page.selectOption('#topic','Навигация');
  assert.equal(await count('.dot:not(.filtered)'),nav.length);
  await click('#clear');
  await checkSearchLinks(page,pages);
  await page.fill('#q','ВП:НИ');
  await page.keyboard.press('Enter');
  assert.equal(await page.locator('#panel h2').innerText(),'НИ');
  assert.match(await page.locator('#panel').innerText(),/Малые изменения/);
  assert.equal(await count('line.edge'),await count('#panel .row'));
  await click('#panel .row');
  assert.equal(await page.locator('#panel h2').innerText(),'Авторитетные источники');
  await click('[data-back]');

  await click('[data-view=list]');
  assert.equal(await count('.list-card'),new Set(pages.map(p => p.topic)).size);
  const sections = new Set(pages.map(p => p.topic + '/' + p.sub));
  assert.equal(await count('.list-card details'),sections.size);
  await click('.list-card summary');
  assert.equal(await count('details[open]'),1);
  await click('#expand');
  assert.equal(await count('details[open]'),sections.size);
  await click('#expand');
  assert.equal(await count('details[open]'),0);
  await click('[data-by=status]');
  assert.equal(await count('.list-card'),new Set(pages.map(p => p.status)).size);
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(() => document.body.scrollWidth),390);
  await page.emulateMedia({reducedMotion:'reduce'});
  await click('[data-view=map]');
  await click('[data-by=topic]');
  assert.equal(await count('#labels.moving'),0);
  await checkHideOld(page,pages);
  await checkHideSubpages(page,pages);
  assert.deepEqual(errors,[]);
  console.log('Карта, даты, переходы, фильтры, список и мобильный вид проверены.');
}

(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true});
  try {
    await checkExclusions(browser);
    await checkPanel(browser);
    await check(browser);
    await checkBranches(browser);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.message.slice(0,500));
  process.exitCode = 1;
});
