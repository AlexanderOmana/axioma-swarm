const { chromium } = require('playwright');
(async()=>{
  const b=await chromium.launch();
  const d=await b.newPage({viewport:{width:1280,height:900}});
  await d.goto('http://localhost:8931/mockup-backend.html');await d.waitForTimeout(400);
  const a11y=await d.evaluate(()=>{
    const out={};
    out.lang=document.documentElement.lang||'(none)';
    out.title=document.title||'(none)';
    out.unnamedButtons=[...document.querySelectorAll('button')].filter(b=>!b.textContent.trim()&&!b.getAttribute('aria-label')).length;
    out.inputsNoLabel=[...document.querySelectorAll('input,select,textarea')].filter(i=>!i.id&&!i.getAttribute('aria-label')&&!i.closest('label')&&!i.placeholder).length;
    out.landmarks={main:!!document.querySelector('main'),nav:!!document.querySelector('nav'),aside:!!document.querySelector('aside')};
    out.h1=document.querySelectorAll('h1').length;
    return out;
  });
  console.log('A11Y:',JSON.stringify(a11y));
  await d.keyboard.press('Tab');
  console.log('first tab focus:',await d.evaluate(()=>document.activeElement.className||document.activeElement.tagName));
  // open a modal and check focus/escape
  await d.evaluate(()=>{const el=document.querySelector('[data-nav="plano"]');el.click()});
  await d.waitForTimeout(200);
  await d.evaluate(()=>{const el=document.querySelector('.card[data-space]');el.click()});
  await d.waitForTimeout(200);
  const modalInfo=await d.evaluate(()=>({open:document.getElementById('modalBackdrop').classList.contains('open'),focus:document.activeElement.tagName}));
  console.log('modal:',JSON.stringify(modalInfo));
  await d.keyboard.press('Escape');await d.waitForTimeout(150);
  console.log('modal closed by esc:',await d.evaluate(()=>!document.getElementById('modalBackdrop').classList.contains('open')));
  await d.close();await b.close();
})();
