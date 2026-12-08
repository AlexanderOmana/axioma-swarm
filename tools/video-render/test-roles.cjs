const { chromium } = require('playwright');
(async()=>{
  const b=await chromium.launch();
  const p=await b.newPage({viewport:{width:1280,height:900}});
  const errs=[];p.on('pageerror',e=>errs.push(e.message));
  await p.goto('http://localhost:8931/mockup-backend.html');await p.waitForTimeout(300);
  for(const r of ['DIRECTOR','FINANZASLEGAL','OPERACIONES']){
    await p.click(`[data-role="${r}"]`);await p.waitForTimeout(250);
    const nav=await p.locator('.nav button').allTextContents();
    const newEv=await p.locator('[data-newevent]').count();
    console.log(r,'→',nav.length,'items | nuevo evento btn:',newEv);
    console.log('  ',nav.join('|'));
  }
  console.log('errors:',errs.length?errs:'none');
  await p.screenshot({path:'/tmp/roles.png'});
  await b.close();
})();
