const { chromium } = require('playwright');
(async()=>{
  const b=await chromium.launch();
  const p=await b.newPage({viewport:{width:1280,height:900}});
  const errs=[];p.on('pageerror',e=>errs.push(e.message));
  await p.goto('http://localhost:8931/mockup-backend.html');await p.waitForTimeout(300);
  await p.click('[data-nav="finanzas"]');await p.waitForTimeout(200);
  await p.click('[data-fin-tab="calculadora"]');await p.waitForTimeout(300);
  console.log('totals:',await p.locator('#calcTotBs').innerText(),'|',await p.locator('#calcTotUsd').innerText());
  console.log('detail:',(await p.locator('#calcDetail').innerText()).slice(0,120).replace(/\n/g,' '));
  // add row + type
  await p.click('[data-calc-add]');await p.waitForTimeout(200);
  const inputs=await p.locator('[data-calc-amt]').count();
  console.log('rows now:',inputs);
  await p.locator('[data-calc-amt="2"]').fill('500');await p.waitForTimeout(200);
  await p.locator('[data-calc-cur="2"]').selectOption('USD');await p.waitForTimeout(200);
  console.log('after add $500:',await p.locator('#calcTotUsd').innerText());
  // switch rate
  await p.click('[data-calc-rate="BCV"]');await p.waitForTimeout(200);
  console.log('BCV rate → USD total:',await p.locator('#calcTotUsd').innerText());
  console.log('errors:',errs.length?errs:'none');
  await p.screenshot({path:'/tmp/calc.png'});
  await b.close();
})();
