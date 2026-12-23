// Trusted acceptance scenario for the ten-question exercise, independent of generated tests.
const assert = require('node:assert/strict');
module.exports = async (p,width,log) => {
  const button = name=>p.getByRole('button',{name});
  const ops=p.getByRole('checkbox');
  assert.equal(await ops.count(),4,'expected four checkboxes');
  for(let i=0;i<4;i++) await ops.nth(i).uncheck();
  if(await button(/开始练习/).isEnabled()) await button(/开始练习/).click();
  await p.getByText(/请选择至少一种运算/).first().waitFor();
  for(let i=width===390?3:0;i<4;i++) await ops.nth(i).check();
  await button(/开始练习/).click();
  const input=p.locator('input:visible:not([type=checkbox])').first();
  const seen=new Set();
  for(let i=1;i<=10;i++){
    await input.waitFor();
    const q=(await p.innerText('body')).match(/(\d+)\s*([+÷×*/−-])\s*(\d+)\s*=/);
    assert(q,'missing arithmetic question '+i);
    const a=+q[1], b=+q[3], op=q[2].replace('÷','/').replace('×','*').replace('−','-');
    if(width===390) assert.equal(op,'/','division only');
    const v={'+':a+b,'-':a-b,'*':a*b,'/':a/b}[op];
    assert(Number.isInteger(v)&&v>=0,'invalid result');
    assert(op==='/'?b>=1&&b<=9&&v<=9:Math.max(a,b)<=(op==='*'?9:20),'operand out of range');
    assert(!seen.has(a+op+b),'duplicate question');seen.add(a+op+b);
    if(i===1) for(const x of ['','-1','1.5']){
      await input.fill(x);await input.press('Enter');
      assert(await input.isEditable(),'invalid input consumed a question');
    }
    await input.fill(String(v+(i===3?1:0)));await input.press('Enter');
    if(i===10) assert(await button(/查看成绩/).isVisible(),'After submitting question 10 show 查看成绩 button before rendering results. Preserve unit contract: round.view already becomes result. Change UI only. In handleSubmit final else keep quiz visible, disable input and submit, show feedback, enable/show btnNext labeled 查看成绩. In handleNext if view is result render results before guard.');
    assert(await input.isDisabled()||await input.getAttribute('readonly')!==null,'answer not locked');
    await button(i===10?/查看成绩/:/下一题/).click();
  }
  const text=(await p.innerText('body')).replace(/\s/g,'');
  assert(/9\/10/.test(text)&&/90%/.test(text)&&/错题/.test(text),'expected 9/10, 90% and mistakes: '+text.slice(0,180));
  log.push({width,questions:[...seen],result:text.slice(0,230)});
  await button(/再练一轮/).click();await button(/开始练习/).waitFor();
};
