const { chromium } = require('playwright');
const BASE='http://localhost:8931/mockup-backend.html';
const NAV=['inicio','expositores','plano','estado','resumen','finanzas','patrocinios','bonificaciones','programacion','legal','reportes','importar','auditoria'];
(async()=>{
  const b=await chromium.launch();
  const results={errors:[],overflow:[],missing:[],fails:[]};

  async function newPage(w,h){
    const p=await b.newPage({viewport:{width:w,height:h}});
    p.errors=[];p.on('pageerror',e=>p.errors.push(e.message));
    p.conerrs=[];p.on('console',m=>{if(m.type()==='error')p.conerrs.push(m.text())});
    return p;
  }

  // ============ DESKTOP: all views ============
  let p=await newPage(1280,900);
  await p.goto(BASE);await p.waitForTimeout(400);
  for(const v of NAV){
    await p.click(`[data-nav="${v}"]`);await p.waitForTimeout(150);
    const ov=await p.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth+2);
    if(ov)results.overflow.push('desktop:'+v);
    const txt=await p.evaluate(()=>document.getElementById('main').innerText.length);
    if(txt<50)results.missing.push('desktop:'+v);
  }
  // role switch: OPERACIONES should hide 3 modules
  await p.click('[data-role="OPERACIONES"]');await p.waitForTimeout(200);
  const opCount=await p.locator('.nav button').count();
  const opNav=await p.locator('.nav button').allTextContents();
  console.log('OPERACIONES nav items:',opCount,opNav.join('|'));
  // back to director
  await p.click('[data-role="DIRECTOR"]');
  // expositores: open expediente modal
  await p.click('[data-nav="expositores"]');await p.waitForTimeout(150);
  const openBtns=await p.locator('[data-open-exp]').count();
  console.log('expediente buttons:',openBtns);
  if(openBtns){await p.locator('[data-open-exp]').first().click();await p.waitForTimeout(200);
    console.log('expediente tabs:',await p.locator('[data-tab]').count());}
  // finanzas tabs
  await p.click('[data-nav="finanzas"]');await p.waitForTimeout(150);
  console.log('fin tabs:',await p.locator('[data-fin-tab]').count());
  // plano: space modal + edit mode
  await p.click('[data-nav="plano"]');await p.waitForTimeout(150);
  await p.locator('.card[data-space]').first().click();await p.waitForTimeout(200);
  const modalOpen=await p.locator('#modalBackdrop.open').count();
  console.log('plano modal open:',modalOpen);
  await p.keyboard.press('Escape');
  await p.click('[data-edit-mode]');await p.waitForTimeout(150);
  console.log('edit mode on, move btn:',await p.locator('[data-move-mode]').count());
  // nuevo evento
  await p.click('[data-newevent]');await p.waitForTimeout(200);
  console.log('new event modal:',await p.locator('#modalBackdrop.open').count(),
    (await p.locator('#modal').innerText()).slice(0,60).replace(/\n/g,' '));
  await p.keyboard.press('Escape');
  results.desktopErrors=p.errors.concat(p.conerrs);
  await p.close();

  // ============ MOBILE 375px ============
  p=await newPage(375,812);
  await p.goto(BASE);await p.waitForTimeout(400);
  // hamburger visible?
  const menuVisible=await p.locator('.menu-btn').isVisible();
  console.log('mobile menu-btn visible:',menuVisible);
  // sidebar closed initially?
  const sideOpen0=await p.evaluate(()=>document.getElementById('sidebar').classList.contains('open'));
  console.log('sidebar initially closed:',!sideOpen0);
  // open sidebar
  await p.click('.menu-btn');await p.waitForTimeout(400);
  const sideOpen1=await p.evaluate(()=>document.getElementById('sidebar').classList.contains('open'));
  const scrimOpen=await p.evaluate(()=>document.getElementById('sidebarScrim').classList.contains('open'));
  console.log('after click: sidebar open:',sideOpen1,'scrim open:',scrimOpen);
  await p.screenshot({path:'/tmp/mob-sidebar-open.png'});
  // close via scrim
  await p.mouse.click(340,400);await p.waitForTimeout(400);
  const sideOpen2=await p.evaluate(()=>document.getElementById('sidebar').classList.contains('open'));
  console.log('after scrim click closed:',!sideOpen2);
  // reopen, close via X button
  await p.click('.menu-btn');await p.waitForTimeout(300);
  await p.click('#sidebarClose');await p.waitForTimeout(300);
  const sideOpen3=await p.evaluate(()=>document.getElementById('sidebar').classList.contains('open'));
  console.log('after X button closed:',!sideOpen3);
  // reopen, Escape
  await p.click('.menu-btn');await p.waitForTimeout(300);
  await p.keyboard.press('Escape');await p.waitForTimeout(300);
  const sideOpen4=await p.evaluate(()=>document.getElementById('sidebar').classList.contains('open'));
  console.log('after Escape closed:',!sideOpen4);
  // nav through mobile: open menu, click a module
  await p.click('.menu-btn');await p.waitForTimeout(300);
  await p.click('[data-nav="finanzas"]');await p.waitForTimeout(300);
  const sideOpen5=await p.evaluate(()=>document.getElementById('sidebar').classList.contains('open'));
  const scrimOpen5=await p.evaluate(()=>document.getElementById('sidebarScrim').classList.contains('open'));
  console.log('nav click closes sidebar:',!sideOpen5&&!scrimOpen5);
  // all views mobile overflow
  for(const v of NAV){
    if(!(await p.locator(`[data-nav="${v}"]`).count())){await p.click('.menu-btn');await p.waitForTimeout(250)}
    await p.click(`[data-nav="${v}"]`).catch(()=>{});await p.waitForTimeout(150);
    const ov=await p.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth+2);
    if(ov)results.overflow.push('mobile:'+v);
  }
  results.mobileErrors=p.errors.concat(p.conerrs);
  await p.screenshot({path:'/tmp/mob-finanzas.png'});
  await p.close();

  // ============ ACCESSIBILITY quick checks ============
  p=await newPage(1280,900);
  await p.goto(BASE);await p.waitForTimeout(400);
  const a11y=await p.evaluate(()=>{
    const out={};
    out.lang=document.documentElement.lang||'(none)';
    out.title=document.title||'(none)';
    out.unnamedButtons=[...document.querySelectorAll('button')].filter(b=>!b.textContent.trim()&&!b.getAttribute('aria-label')&&!b.querySelector('svg[aria-label]')).length;
    out.imagesNoAlt=[...document.querySelectorAll('img')].filter(i=>!i.hasAttribute('alt')).length;
    out.inputsNoLabel=[...document.querySelectorAll('input,select,textarea')].filter(i=>!i.id&&!i.getAttribute('aria-label')&&!i.closest('label')).length;
    out.landmarks={main:!!document.querySelector('main'),nav:!!document.querySelector('nav'),aside:!!document.querySelector('aside')};
    return out;
  });
  console.log('A11Y:',JSON.stringify(a11y));
  // contrast sample: muted text color
  const contrast=await p.evaluate(()=>{
    const el=document.querySelector('.topbar p, .muted, [style*="muted"]');
    return getComputedStyle(document.body).backgroundColor;
  });
  console.log('body bg:',contrast);
  await p.close();await b.close();

  console.log('\n=== RESULT ===');
  console.log('overflow:',results.overflow.length?results.overflow:'none');
  console.log('missing:',results.missing.length?results.missing:'none');
  console.log('desktop errors:',results.desktopErrors.length?results.desktopErrors:'none');
  console.log('mobile errors:',results.mobileErrors.length?results.mobileErrors:'none');
})();
