"""Deterministic model output for the arithmetic E2E case only."""

FILES = {
    "math.js": """function solve(a, op, b) {
  switch (op) {
    case '+': return a+b;
    case '-': return a-b;
    case '*': return a*b;
    case '/': if (b !== 0) return a/b;
  }
  throw new RangeError('无效运算');
}
if (typeof module !== 'undefined') module.exports = solve;
""",
    "index.html": """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>四则运算练习</title><style>
body{background:#edf4fa;color:#16344a;font:20px system-ui}
main{margin:10vh auto;padding:2em;max-width:26em;background:white;border-radius:1em}
button,input{font:inherit;padding:.45em;border:1px solid #146578;border-radius:.4em}
button{background:#146578;color:white} input{width:6em} output{display:block;margin:1em 0}
</style></head><body><main><h1>四则运算练习</h1>
<form novalidate><label><span id="question"></span> = <input required type="text" inputmode="numeric" id="answer"></label>
<button>检查答案</button></form><output id="result"></output>
<button id="next">下一题</button><p id="score">答对 0 / 0</p><button hidden id="restart">重新开始</button></main>
<script src="math.js"></script><script>
const el=id=>document.getElementById(id);
let a,b,op,count=0,correct=0;
function next(){
  op='+-*/'[count%4]; b=1+Math.floor(Math.random()*9);
  a=1+Math.floor(Math.random()*9); if(op==='/') a*=b;
  el('question').textContent=[a,op,b].join(' ');
  el('answer').disabled=false; el('answer').value=''; el('result').textContent='';
  document.querySelector('form button').disabled=false;
  el('next').disabled=true;
}
document.querySelector('form').onsubmit=e=>{
  e.preventDefault();
  if(el('answer').disabled) return;
  if(!/^-?[0-9]+$/.test(el('answer').value.trim())) {
    el('result').textContent='请输入整数'; return;
  }
  const expected=solve(a,op,b), ok=Number(el('answer').value)===expected;
  el('result').textContent=ok?'正确':'错误，正确答案为 '+expected;
  count++; if(ok) correct++;
  el('score').textContent='答对 '+correct+' / '+count;
  document.querySelector('form button').disabled=true;
  el('answer').disabled=true;
  el('next').disabled=count===8; el('restart').hidden=count!==8;
};
el('restart').onclick=()=>{
  count=correct=0; el('score').textContent='答对 0 / 0'; el('restart').hidden=true; next();
};
el('next').onclick=next; next();
</script></body></html>""",
    "tests/math.test.js": """const test=require('node:test');
const assert=require('node:assert/strict');
const solve=require('../math.js');
for(const [op,expected] of [['+',11],['-',5],['*',24],['/',8/3]])
  test(op,()=>assert.equal(solve(8,op,3),expected));
test('zero',()=>assert.throws(()=>solve(1,'/',0),RangeError));
""",
    "README.md": """# 四则运算练习
用浏览器打开 index.html，输入答案并检查，点击下一题。刷新后计分重置。
在项目根目录用 Node.js 运行 `node --test tests/math.test.js`。""",
}


def fixture(task, payload):
    if task == "project_probe":
        return {"questions": []}
    if task == "project_plan":
        return {"contracts": "solve(a, op, b) 四则运算，除零报错",
                "files": [{"path": path, "purpose": purpose, "dependencies": deps}
                          for path, purpose, deps in [
                              ("math.js", "四则运算", []),
                              ("index.html", "练习与计分", ["math.js"]),
                              ("tests/math.test.js", "验证四则运算", ["math.js"]),
                              ("README.md", "启动说明", ["index.html"]) ]],
                "acceptance": {"runtime": "node", "surface": "static", "entry": "index.html",
                               "tests": ["tests/math.test.js"]}}
    if task == "project_file":
        return {"content": FILES[payload["当前文件"]["path"]]}
    if task == "project_review":
        return {"findings": []}
    raise ValueError(f"未配置离线构建响应 {task}")
