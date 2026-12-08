const { chromium } = require('playwright');
(async()=>{
  const b=await chromium.launch();
  const p=await b.newPage({viewport:{width:1280,height:900}});
  const errs=[];p.on('pageerror',e=>errs.push(e.message));
  p.on('console',m=>{if(m.type()==='error')errs.push(m.text())});
  await p.goto('http://localhost:8931/mockup-backend.html');
  await p.waitForTimeout(2500); // wait for fetch
  const rates=await p.evaluate(()=>({bcv:tasas.BCV,usdt:tasas.BINANCE}));
  console.log('rates after fetch:',JSON.stringify(rates));
  await p.click('[data-nav="finanzas"]');await p.waitForTimeout(200);
  await p.click('[data-fin-tab="tasas"]');await p.waitForTimeout(300);
  console.log('Tasas tab text:',(await p.locator('main').innerText()).match(/Tasa USDT[\s\S]{0,80}/)?.[0]);
  await p.click('[data-fin-tab="calculadora"]');await p.waitForTimeout(300);
  console.log('calc totals:',await p.locator('#calcTotBs').innerText(),'|',await p.locator('#calcTotUsd').innerText());
  await p.click('[data-calc-refresh]');await p.waitForTimeout(1500);
  console.log('toast:',await p.locator('#toast').innerText());
  console.log('errors:',errs.length?errs:'none');
  await p.screenshot({path:'/tmp/tasas.png'});
  await b.close();
})();
