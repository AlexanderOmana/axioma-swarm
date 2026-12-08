const { chromium } = require('playwright');
const BASE='http://localhost:8931/mockup-backend.html';
const NAV=['inicio','expositores','plano','estado','resumen','finanzas','patrocinios','bonificaciones','programacion','legal','reportes','importar','auditoria'];
(async()=>{
  const b=await chromium.launch();
  const results={overflow:[],errors:[]};
  const p=await b.newPage({viewport:{width:375,height:812}});
  p.on('pageerror',e=>results.errors.push(e.message));
  p.on('console',m=>{if(m.type()==='error')results.errors.push(m.text())});
  await p.goto(BASE);await p.waitForTimeout(400);

  // mobile: nav each view via DOM click (sidebar closed = hidden buttons)
  for(const v of NAV){
    await p.evaluate(id=>{const el=document.querySelector(`[data-nav="${id}"]`);if(el)el.click()},v);
    await p.waitForTimeout(120);
    const ov=await p.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth+2);
    const sw=await p.evaluate(()=>document.documentElement.scrollWidth);
    if(ov)results.overflow.push(v+'(sw='+sw+')');
  }
  console.log('mobile overflow:',results.overflow.length?results.overflow:'none');
  // screenshots of a few key mobile views
  for(const v of ['inicio','plano','finanzas']){
    await p.evaluate(id=>{const el=document.querySelector(`[data-nav="${id}"]`);if(el)el.click()},v);
    await p.waitForTimeout(200);
    await p.screenshot({path:`/tmp/mob-${v}.png`});
  }
  // check sidebar open state doesn't block content (scrim pointer-events)
  await p.click('.menu-btn');await p.waitForTimeout(300);
  const scrimPE=await p.evaluate(()=>getComputedStyle(document.getElementById('sidebarScrim')).pointerEvents);
  console.log('scrim pointer-events when open:',scrimPE);
  await p.screenshot({path:'/tmp/mob-menu-open.png'});
  await p.keyboard.press('Escape');await p.waitForTimeout(200);
  const closed=await p.evaluate(()=>!document.getElementById('sidebar').classList.contains('open'));
  console.log('escape closes:',closed);

  // role switch on mobile
  await p.click('.menu-btn');await p.waitForTimeout(300);
  await p.click('[data-role="OPERACIONES"]');await p.waitForTimeout(200);
  const cnt=await p.evaluate(()=>document.querySelectorAll('.nav button').length);
  console.log('operaciones items (mobile):',cnt);
  await p.close();

  // desktop a11y checks
  const d=await b.newPage({viewport:{width:1280,height:900}});
  await d.goto(BASE);await p.waitForTimeout(300);
  const a11y=await d.evaluate(()=>{
    const out={};
    out.lang=document.documentElement.lang||'(none)';
    out.title=document.title||'(none)';
    out.unnamedButtons=[...document.querySelectorAll('button')].filter(b=>!b.textContent.trim()&&!b.getAttribute('aria-label')).length;
    out.inputsNoLabel=[...document.querySelectorAll('input,select,textarea')].filter(i=>!i.id&&!i.getAttribute('aria-label')&&!i.closest('label')&&!i.placeholder).length;
    out.landmarks={main:!!document.querySelector('main'),nav:!!document.querySelector('nav'),aside:!!document.querySelector('aside')};
    out.h1Count=document.querySelectorAll('h1').length;
    return out;
  });
  console.log('A11Y:',JSON.stringify(a11y));
  // tab order sanity: first Tab focuses menu-btn or brand
  await d.keyboard.press('Tab');
  const focused=await d.evaluate(()=>document.activeElement.className||document.activeElement.tagName);
  console.log('first tab focus:',focused);
  await d.close();await b.close();
  console.log('errors:',results.errors.length?results.errors:'none');
})();
