const { chromium } = require('playwright');
const NAV=['inicio','expositores','plano','estado','resumen','finanzas','patrocinios','bonificaciones','programacion','legal','reportes','importar','auditoria'];
(async()=>{
  const b=await chromium.launch();
  for(const [w,h,name] of [[1280,900,'desktop'],[768,1024,'tablet']]){
    const p=await b.newPage({viewport:{width:w,height:h}});
    const errs=[];p.on('pageerror',e=>errs.push(e.message));
    await p.goto('http://localhost:8931/mockup-backend.html');await p.waitForTimeout(300);
    const bad=[];
    for(const v of NAV){
      await p.evaluate(id=>{const el=document.querySelector(`[data-nav="${id}"]`);if(el)el.click()},v);
      await p.waitForTimeout(120);
      const ov=await p.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth+2);
      const empty=await p.evaluate(()=>document.getElementById('main').innerText.trim().length<30);
      if(ov||empty)bad.push(v+(ov?'/overflow':'')+(empty?'/empty':''));
    }
    console.log(name+':',bad.length?bad.join(','):'all 13 views OK','| errors:',errs.length?errs:'none');
    await p.close();
  }
  await b.close();
})();
