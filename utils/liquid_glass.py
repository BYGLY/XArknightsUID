"""渲染卡片统一使用的「液态玻璃」背景（与主页同一套视觉语言）。"""

LIQUID_CSS = """
html,body{background:#04070c!important;}
.container{background:transparent!important;box-shadow:none!important;}
.glass,.card,.stat,.time-card,.recipe{background-color:rgba(7,12,19,.58)!important;}
.lq-bg{position:fixed;inset:0;width:100vw;height:100vh;z-index:0;display:block;}
.lq-veil{position:fixed;inset:0;z-index:0;pointer-events:none;
  background:radial-gradient(80% 74% at 22% 40%,rgba(3,6,11,.9),rgba(3,6,11,.48) 56%,rgba(3,6,11,.16) 78%),
             linear-gradient(180deg,rgba(3,6,10,.35),transparent 22%,transparent 74%,rgba(3,6,10,.72));}
.lq-grain{position:fixed;inset:0;z-index:1;pointer-events:none;opacity:.045;mix-blend-mode:overlay;
  background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='140' height='140'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3'/></filter><rect width='140' height='140' filter='url(%23n)' opacity='.5'/></svg>");}
"""

LIQUID_HTML = '<canvas class="lq-bg" id="lq-bg"></canvas><div class="lq-veil"></div><div class="lq-grain"></div>'

LIQUID_JS = """
(function(){
  var cv=document.getElementById('lq-bg'); if(!cv) return;
  var gl=null; try{gl=cv.getContext('webgl',{antialias:false,alpha:false});}catch(e){}
  if(!gl){cv.style.display='none';return;}
  var vs='attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}';
  var fs=[
  'precision highp float;uniform vec2 R;uniform float T;',
  'float h(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}',
  'float n(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);',
  ' return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),f.x),f.y);}',
  'float fbm(vec2 p){float v=0.,a=.5;for(int i=0;i<5;i++){v+=a*n(p);p*=2.03;a*=.5;}return v;}',
  'void main(){',
  ' vec2 uv=gl_FragCoord.xy/R.xy;',
  ' vec2 p=(gl_FragCoord.xy-.5*R.xy)/min(R.x,R.y);',
  ' float t=T*.05;',
  ' float w=fbm(p*1.15+t*.7);',
  ' vec2 q=p+vec2(fbm(p*1.9+t*1.3),fbm(p*1.9-t*1.1))*.42;',
  ' float f=fbm(q*1.7+vec2(t*.9,-t*.6));',
  ' float b1=smoothstep(.40,.55,f)-smoothstep(.55,.74,f);',
  ' float b2=smoothstep(.58,.74,w)-smoothstep(.74,.90,w);',
  ' vec3 col=vec3(.012,.035,.062);',
  ' col+=vec3(.05,.42,.40)*b1*1.3;',
  ' col+=vec3(.30,.24,.62)*b2*1.05;',
  ' col+=vec3(.62,.40,.20)*smoothstep(.78,.98,f)*.5;',
  ' float ca=pow(abs(sin(f*11.0+t*3.2)),20.0)*.30;',
  ' ca+=pow(abs(sin(f*5.0-t*2.2+1.7)),26.0)*.14;',
  ' col+=ca*vec3(.45,.95,.85);',
  ' float r=length(p*.9);',
  ' col*=1.0-smoothstep(.42,1.45,r)*.82;',
  ' col.r+=(fbm(q*1.7+vec2(t*.9-.01,-t*.6))-f)*.22;',
  ' col.b+=(f-fbm(q*1.7+vec2(t*.9+.01,-t*.6)))*.18;',
  ' col=pow(max(col,0.),vec3(.92));',
  ' col+=(h(gl_FragCoord.xy+fract(T)*100.)-.5)*.02;',
  ' gl_FragColor=vec4(col,1.);}'].join('\\n');
  function sh(t2,s){var x=gl.createShader(t2);gl.shaderSource(x,s);gl.compileShader(x);return x;}
  var pr=gl.createProgram();
  gl.attachShader(pr,sh(gl.VERTEX_SHADER,vs));
  gl.attachShader(pr,sh(gl.FRAGMENT_SHADER,fs));
  gl.linkProgram(pr); if(!gl.getProgramParameter(pr,gl.LINK_STATUS)){cv.style.display='none';return;}
  gl.useProgram(pr);
  var b=gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER,b);
  gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,3,-1,-1,3]),gl.STATIC_DRAW);
  var loc=gl.getAttribLocation(pr,'p'); gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc,2,gl.FLOAT,false,0,0);
  var uR=gl.getUniformLocation(pr,'R'), uT=gl.getUniformLocation(pr,'T');
  var t0=performance.now(), frames=0;
  function draw(){
    var w2=Math.floor(innerWidth*0.7), h2=Math.floor(innerHeight*0.7);
    cv.width=w2; cv.height=h2; gl.viewport(0,0,w2,h2);
    gl.uniform2f(uR,w2,h2);
    gl.uniform1f(uT,(performance.now()-t0)/1000);
    gl.drawArrays(gl.TRIANGLES,0,3);
    // 只画前 8 帧就停：截图只需要一张，避免浏览器常驻后持续占用 CPU
    if (++frames < 8) requestAnimationFrame(draw);
  }
  draw();
})();
"""


def liquid_context() -> dict:
    return {"liquid_css": LIQUID_CSS, "liquid_html": LIQUID_HTML, "liquid_js": LIQUID_JS}
