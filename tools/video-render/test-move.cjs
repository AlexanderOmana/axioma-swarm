const { chromium } = require('playwright');
(async()=>{
  const b=await chromium.launch();
  const p=await b.newPage({viewport:{width:1280,height:900}});
  const errs=[];p.on('pageerror',e=>errs.push(e.message));
  await p.goto('http://localhost:8931/mockup-backend.html');await p.waitForTimeout(300);
  await p.click('[data-nav="plano"]');await p.waitForTimeout(200);
  await p.locator('.card[data-space="C1-1"]').click();await p.waitForTimeout(200);
  console.log('readonly detail modal:',await p.locator('#modalBackdrop.open').count());
  await p.keyboard.press('Escape');
  await p.click('[data-edit-mode]');await p.waitForTimeout(200);
  console.log('mover chips:',await p.locator('.card[data-space] .chip').count());
  await p.locator('.card[data-space="C1-1"]').click();await p.waitForTimeout(250);
  const modalTxt=await p.locator('#modal').innerText();
  console.log('picker modal:',modalTxt.slice(0,90).replace(/\n/g,' | '));
  const destBtns=await p.locator('[data-move-to]').count();
  console.log('destinations:',destBtns);
  await p.locator('[data-move-to]').first().click();await p.waitForTimeout(300);
  console.log('toast:',await p.locator('#toast').innerText());
  // verify assignment moved
  const c12=await p.evaluate(()=>{const cards=[...document.querySelectorAll('.card[data-space]')];const c=cards.find(x=>x.dataset.space==='C1-2');return c?c.innerText.replace(/\n/g,' | '):'no'});
  console.log('C1-2 now:',c12.slice(0,100));
  console.log('errors:',errs.length?errs:'none');
  await p.screenshot({path:'/tmp/plano-edit-mode.png'});
  await b.close();
})();
