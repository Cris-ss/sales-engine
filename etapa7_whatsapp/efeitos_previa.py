"""Biblioteca de efeitos de movimento das prévias: código PRONTO, em CSS + JavaScript puro, que o gerador encaixa.

Por que existe: sem peças prontas, cada prévia improvisava o movimento e ficava "seca".

Origem (ver `LICENCAS_EFEITOS.md`):
- Convertidos de componentes do 21st.dev cujo código é público com licença MIT: Magic UI (github.com/magicuidesign/magicui,
  © Magic UI) e Corsair UI (github.com/KevinGirelli/corsair-ui, © 2026 Kevin Girelli). Os originais são React + Tailwind
  + motion; aqui foram reescritos em CSS/JS puro, mantendo o desenho e os tempos. Cada um leva o aviso de origem no CSS.
- Os marcados "próprio" foram escritos do zero aqui.

Contrato de cada efeito:
- cores pelas variáveis --m-primaria, --m-acento, --m-fundo e --m-texto (a prévia define no :root com a paleta dela);
- classes com prefixo .m- (não colidem com as da prévia); JS isolado, sem bibliotecas;
- respeita prefers-reduced-motion e pausa fora da tela; conteúdo nunca fica invisível sem JS.

`escolher_efeitos(previa_id, tema)` sorteia, de forma estável por prévia, 1 fundo, 1 efeito de título, 1 de cartões e
2 extras; `bloco_efeitos` vira o trecho do prompt.
"""
from __future__ import annotations

import random

_RM = "const RM=matchMedia('(prefers-reduced-motion: reduce)').matches;"
_MU = "Magic UI (21st.dev), MIT, © Magic UI"
_CS = "Corsair UI (21st.dev), MIT, © 2026 Kevin Girelli"


def _aviso(componente: str, origem: str) -> str:
    return f"/* Adaptado de {componente}, {origem} */"


# Canvas comum aos fundos animados próprios: ajusta ao tamanho do pai, lê a cor das variáveis, pausa fora da tela.
_CANVAS_BASE = (
    "function mCanvas(cv,desenha){" + _RM +
    "const ctx=cv.getContext('2d');let w=0,h=0,t=0,vis=true,raf=0;const dpr=Math.min(devicePixelRatio||1,1.5);"
    "const tmp=document.createElement('canvas').getContext('2d');"
    "function cor(n,f){tmp.fillStyle=getComputedStyle(cv).getPropertyValue(n).trim()||f;tmp.fillRect(0,0,1,1);"
    "return Array.from(tmp.getImageData(0,0,1,1).data).slice(0,3)}"
    "function tam(){const r=cv.parentElement.getBoundingClientRect();w=r.width;h=r.height;cv.width=w*dpr;cv.height=h*dpr;"
    "ctx.setTransform(dpr,0,0,dpr,0,0)}"
    "tam();new ResizeObserver(()=>{tam();if(!raf){ctx.clearRect(0,0,w,h);desenha(ctx,w,h,t,cor)}}).observe(cv.parentElement);"
    "new IntersectionObserver(e=>{vis=e[0].isIntersecting;if(vis&&!RM&&!raf)raf=requestAnimationFrame(loop)}).observe(cv);"
    "function loop(){raf=0;if(!vis||document.hidden)return;t+=1/60;ctx.clearRect(0,0,w,h);desenha(ctx,w,h,t,cor);"
    "raf=requestAnimationFrame(loop)}"
    "ctx.clearRect(0,0,w,h);desenha(ctx,w,h,0,cor);if(!RM)raf=requestAnimationFrame(loop)}"
)

_MASCARA_BORDA = ("-webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);-webkit-mask-composite:xor;"
                  "mask:linear-gradient(#000 0 0) content-box exclude,linear-gradient(#000 0 0);")

EFEITOS: dict[str, dict] = {
    # ================================================================== fundos do topo
    "aurora": {
        "nome": "Aurora: três luzes suaves que derivam", "tipo": "fundo", "temas": ("claro", "escuro"), "origem": _CS,
        "uso": "fundo do topo: dentro da seção do topo (position:relative; overflow:hidden), atrás do conteúdo (conteúdo com position:relative; z-index:1)",
        "html": '<div class="m-aurora" aria-hidden="true"><span></span><span></span><span></span></div>',
        "css": (
            _aviso("Aurora", _CS) +
            ".m-aurora{position:absolute;inset:0;z-index:0;pointer-events:none;overflow:hidden}"
            ".m-aurora span{position:absolute;width:75%;aspect-ratio:1;border-radius:50%;opacity:var(--m-aurora-forca,.35);"
            "animation:m-aurora 20s ease-in-out infinite alternate}"
            ".m-aurora span:nth-child(1){left:-15%;top:-30%;background:radial-gradient(closest-side,var(--m-primaria,#1d4ed8),transparent)}"
            ".m-aurora span:nth-child(2){left:40%;top:-15%;background:radial-gradient(closest-side,var(--m-acento,#c9a35b),transparent);"
            "animation-duration:27s;animation-delay:-6s}"
            ".m-aurora span:nth-child(3){left:10%;top:35%;background:radial-gradient(closest-side,var(--m-primaria,#1d4ed8),transparent);"
            "animation-duration:34s;animation-delay:-13s}"
            "@keyframes m-aurora{0%{transform:translate(0,0) scale(1)}50%{transform:translate(10%,8%) scale(1.12)}100%{transform:translate(-8%,12%) scale(.94)}}"
            ".m-aurora.m-pausa span{animation-play-state:paused}"
            "@media (prefers-reduced-motion:reduce){.m-aurora span{animation:none}}"
        ),
        "js": "document.querySelectorAll('.m-aurora').forEach(el=>new IntersectionObserver(e=>el.classList.toggle('m-pausa',!e[0].isIntersecting),{rootMargin:'200px'}).observe(el));",
    },
    "grade_cintilante": {
        "nome": "Grade de quadradinhos que cintilam", "tipo": "fundo", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "fundo do topo (canvas absoluto atrás do conteúdo; o pai precisa de position:relative)",
        "html": '<canvas class="m-cintila" aria-hidden="true"></canvas>',
        "css": (
            _aviso("Flickering Grid", _MU) +
            ".m-cintila{position:absolute;inset:0;width:100%;height:100%;z-index:0;pointer-events:none;"
            "-webkit-mask-image:radial-gradient(ellipse 80% 70% at 50% 40%,#000 35%,transparent 80%);mask-image:radial-gradient(ellipse 80% 70% at 50% 40%,#000 35%,transparent 80%)}"
        ),
        "js": (
            "document.querySelectorAll('.m-cintila').forEach(cv=>{" + _RM +
            "const ctx=cv.getContext('2d'),Q=4,G=6,CH=.3,MAX=.3;let cols=0,rows=0,sq=new Float32Array(0),dpr=1,vis=false,last=0,raf=0;"
            "const t=document.createElement('canvas').getContext('2d');t.fillStyle=getComputedStyle(cv).getPropertyValue('--m-acento').trim()||'#c9a35b';"
            "t.fillRect(0,0,1,1);const [r,g,b]=t.getImageData(0,0,1,1).data,base=`rgba(${r},${g},${b},`;"
            "function des(){ctx.clearRect(0,0,cv.width,cv.height);for(let i=0;i<cols;i++)for(let j=0;j<rows;j++){ctx.fillStyle=base+sq[i*rows+j]+')';"
            "ctx.fillRect(i*(Q+G)*dpr,j*(Q+G)*dpr,Q*dpr,Q*dpr)}}"
            "function tam(){const p=cv.parentElement.getBoundingClientRect();dpr=Math.min(devicePixelRatio||1,1.5);cv.width=p.width*dpr;cv.height=p.height*dpr;"
            "cols=Math.ceil(p.width/(Q+G));rows=Math.ceil(p.height/(Q+G));sq=new Float32Array(cols*rows).map(()=>Math.random()*MAX);des()}"
            "function loop(tm){raf=0;if(!vis||document.hidden)return;const dt=last?(tm-last)/1000:0;last=tm;"
            "for(let i=0;i<sq.length;i++)if(Math.random()<CH*dt)sq[i]=Math.random()*MAX;des();raf=requestAnimationFrame(loop)}"
            "tam();new ResizeObserver(tam).observe(cv.parentElement);if(!RM)new IntersectionObserver(e=>{vis=e[0].isIntersecting;last=0;if(vis&&!raf)raf=requestAnimationFrame(loop)}).observe(cv)});"
        ),
    },
    "grade_animada": {
        "nome": "Grade fina com quadrados que acendem e apagam", "tipo": "fundo", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "fundo do topo ou da chamada final (svg absoluto atrás do conteúdo)",
        "html": '<svg class="m-grade" aria-hidden="true"></svg>',
        "css": (
            _aviso("Animated Grid Pattern", _MU) +
            ".m-grade{position:absolute;inset:0;width:100%;height:100%;z-index:0;pointer-events:none;"
            "color:color-mix(in srgb,var(--m-acento,#c9a35b) 50%,transparent);stroke:color-mix(in srgb,var(--m-texto,#111) 14%,transparent);"
            "-webkit-mask-image:radial-gradient(ellipse 75% 70% at 50% 35%,#000 30%,transparent 80%);mask-image:radial-gradient(ellipse 75% 70% at 50% 35%,#000 30%,transparent 80%)}"
            ".m-grade rect.q{fill:currentColor;stroke:none;opacity:0;transition:opacity 4s ease}.m-grade rect.q.on{opacity:.5}"
        ),
        "js": (
            "document.querySelectorAll('.m-grade').forEach((sv,k)=>{" + _RM +
            "const W=40,H=40,N=40,NS='http://www.w3.org/2000/svg',id='m-grade-'+k;"
            "sv.innerHTML=`<defs><pattern id=\"${id}\" width=\"${W}\" height=\"${H}\" patternUnits=\"userSpaceOnUse\" x=\"-1\" y=\"-1\"><path d=\"M.5 ${H}V.5H${W}\" fill=\"none\"/></pattern></defs><rect width=\"100%\" height=\"100%\" fill=\"url(#${id})\"/>`;"
            "if(RM)return;const g=document.createElementNS(NS,'g');sv.appendChild(g);"
            "function pos(r){const b=sv.getBoundingClientRect();r.setAttribute('x',Math.floor(Math.random()*b.width/W)*W);r.setAttribute('y',Math.floor(Math.random()*b.height/H)*H)}"
            "for(let i=0;i<N;i++){const r=document.createElementNS(NS,'rect');r.setAttribute('class','q');r.setAttribute('width',W-1);r.setAttribute('height',H-1);g.appendChild(r);pos(r);"
            "const ciclo=()=>{r.classList.add('on');setTimeout(()=>{r.classList.remove('on');setTimeout(()=>{pos(r);ciclo()},4500)},4500)};setTimeout(ciclo,i*100)}});"
        ),
    },
    "ondulacao": {
        "nome": "Círculos concêntricos pulsando", "tipo": "fundo", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "fundo de um topo centralizado ou da chamada final (div absoluta atrás do conteúdo; o centro fica em --m-onda-y, padrão 50%)",
        "html": '<div class="m-ondulacao" aria-hidden="true"></div>',
        "css": (
            _aviso("Ripple", _MU) +
            ".m-ondulacao{position:absolute;inset:0;z-index:0;pointer-events:none;overflow:hidden;"
            "-webkit-mask-image:linear-gradient(to bottom,#000,transparent);mask-image:linear-gradient(to bottom,#000,transparent)}"
            ".m-ondulacao i{position:absolute;top:var(--m-onda-y,50%);left:50%;border-radius:50%;"
            "border:1px solid color-mix(in srgb,var(--m-acento,#c9a35b) 60%,transparent);background:color-mix(in srgb,var(--m-acento,#c9a35b) 10%,transparent);"
            "box-shadow:0 10px 30px color-mix(in srgb,var(--m-texto,#000) 8%,transparent);transform:translate(-50%,-50%) scale(1);"
            "animation:m-ondula 2.4s ease calc(var(--i)*.2s) infinite}"
            "@keyframes m-ondula{0%,100%{transform:translate(-50%,-50%) scale(1)}50%{transform:translate(-50%,-50%) scale(.9)}}"
            "@media (prefers-reduced-motion:reduce){.m-ondulacao i{animation:none}}"
        ),
        "js": (
            "document.querySelectorAll('.m-ondulacao').forEach(el=>{for(let i=0;i<8;i++){const c=document.createElement('i');const s=210+i*70;"
            "c.style.cssText=`--i:${i};width:${s}px;height:${s}px;opacity:${Math.max(.08,.55-i*.06)}`;el.appendChild(c)}});"
        ),
    },
    "meteoros": {
        "nome": "Meteoros cruzando o céu", "tipo": "fundo", "temas": ("escuro",), "origem": _MU,
        "uso": "fundo de topo ESCURO (div absoluta atrás do conteúdo)",
        "html": '<div class="m-meteoros" aria-hidden="true"></div>',
        "css": (
            _aviso("Meteors", _MU) +
            ".m-meteoros{position:absolute;inset:0;z-index:0;pointer-events:none;overflow:hidden}"
            ".m-meteoros span{position:absolute;top:-5%;width:2px;height:2px;border-radius:50%;background:var(--m-acento,#c9a35b);"
            "box-shadow:0 0 0 1px #ffffff10;transform:rotate(-215deg);animation:m-meteoro linear infinite}"
            ".m-meteoros span::before{content:'';position:absolute;top:50%;width:50px;height:1px;transform:translateY(-50%);"
            "background:linear-gradient(to right,var(--m-acento,#c9a35b),transparent)}"
            "@keyframes m-meteoro{0%{transform:rotate(-215deg) translateX(0);opacity:1}70%{opacity:1}100%{transform:rotate(-215deg) translateX(-500px);opacity:0}}"
            "@media (prefers-reduced-motion:reduce){.m-meteoros{display:none}}"
        ),
        "js": (
            "document.querySelectorAll('.m-meteoros').forEach(el=>{for(let i=0;i<18;i++){"
            "const s=document.createElement('span');s.style.left=(Math.random()*100).toFixed(1)+'%';s.style.animationDelay=(.2+Math.random())+'s';"
            "s.style.animationDuration=Math.floor(2+Math.random()*8)+'s';el.appendChild(s)}});"
        ),
    },
    "feixes": {
        "nome": "Feixes de luz subindo", "tipo": "fundo", "temas": ("escuro",), "origem": "próprio",
        "uso": "fundo de topo ESCURO (div absoluta atrás do conteúdo; pode ficar sobre uma foto escurecida)",
        "html": '<div class="m-feixes" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div>',
        "css": (
            ".m-feixes{position:absolute;inset:-20% 0;z-index:0;pointer-events:none;overflow:hidden;transform:rotate(-12deg)}"
            ".m-feixes i{position:absolute;bottom:-60%;left:var(--x);width:var(--w);height:140%;opacity:.75;filter:blur(16px);"
            "background:linear-gradient(to top,transparent,color-mix(in srgb,var(--m-acento,#c9a35b) 40%,transparent) 50%,transparent);"
            "animation:m-feixe var(--d) linear var(--a) infinite}"
            ".m-feixes i:nth-child(1){--x:6%;--w:70px;--d:11s;--a:-2s}.m-feixes i:nth-child(2){--x:20%;--w:120px;--d:14s;--a:-9s}"
            ".m-feixes i:nth-child(3){--x:36%;--w:60px;--d:9s;--a:-4s}.m-feixes i:nth-child(4){--x:52%;--w:140px;--d:16s;--a:-12s}"
            ".m-feixes i:nth-child(5){--x:66%;--w:80px;--d:12s;--a:-6s}.m-feixes i:nth-child(6){--x:80%;--w:110px;--d:15s;--a:-1s}"
            ".m-feixes i:nth-child(7){--x:92%;--w:60px;--d:10s;--a:-7s}"
            "@keyframes m-feixe{from{transform:translateY(0)}to{transform:translateY(-110%)}}"
            "@media (prefers-reduced-motion:reduce){.m-feixes i{animation:none;bottom:-20%}}"
        ),
        "js": "",
    },
    "ondas": {
        "nome": "Linhas em onda (canvas)", "tipo": "fundo", "temas": ("claro", "escuro"), "origem": "próprio",
        "uso": "fundo do topo ou de uma faixa de chamada (canvas absoluto atrás do conteúdo)",
        "html": '<canvas class="m-ondas" aria-hidden="true"></canvas>',
        "css": ".m-ondas{position:absolute;inset:0;width:100%;height:100%;z-index:0;pointer-events:none;opacity:.9}",
        "js": (
            _CANVAS_BASE +
            "document.querySelectorAll('.m-ondas').forEach(cv=>mCanvas(cv,(c,w,h,t,cor)=>{const [r,g,b]=cor('--m-acento','#c9a35b');"
            "for(let i=0;i<14;i++){c.beginPath();const base=h*.35+i*h*.035;for(let x=0;x<=w;x+=8){"
            "const y=base+Math.sin(x*.004+t*.6+i*.35)*h*.08+Math.sin(x*.011-t*.4+i)*h*.02;x?c.lineTo(x,y):c.moveTo(x,y)}"
            "c.strokeStyle=`rgba(${r},${g},${b},${.06+i*.018})`;c.lineWidth=1.2;c.stroke()}}));"
        ),
    },
    "constelacao": {
        "nome": "Constelação de pontos conectados (canvas)", "tipo": "fundo", "temas": ("escuro",), "origem": "próprio",
        "uso": "fundo de topo ESCURO (canvas absoluto atrás do conteúdo)",
        "html": '<canvas class="m-constelacao" aria-hidden="true"></canvas>',
        "css": ".m-constelacao{position:absolute;inset:0;width:100%;height:100%;z-index:0;pointer-events:none;opacity:.7}",
        "js": (
            _CANVAS_BASE +
            "document.querySelectorAll('.m-constelacao').forEach(cv=>{let p=[],n=0;"
            "mCanvas(cv,(c,w,h,t,cor)=>{if(!w)return;if(!n){n=Math.max(12,Math.min(60,Math.round(w/22)));"
            "p=Array.from({length:n},()=>({x:Math.random(),y:Math.random(),vx:(Math.random()-.5)*.0006,vy:(Math.random()-.5)*.0006}))}"
            "const [r,g,b]=cor('--m-acento','#c9a35b');p.forEach(a=>{a.x=(a.x+a.vx+1)%1;a.y=(a.y+a.vy+1)%1});"
            "for(let i=0;i<n;i++){const a=p[i];c.fillStyle=`rgba(${r},${g},${b},.8)`;c.beginPath();c.arc(a.x*w,a.y*h,1.4,0,7);c.fill();"
            "for(let j=i+1;j<n;j++){const q=p[j],d=Math.hypot((a.x-q.x)*w,(a.y-q.y)*h);if(d<130){c.strokeStyle=`rgba(${r},${g},${b},${.22*(1-d/130)})`;"
            "c.beginPath();c.moveTo(a.x*w,a.y*h);c.lineTo(q.x*w,q.y*h);c.stroke()}}}})});"
        ),
    },
    "pontos_luz": {
        "nome": "Grade de pontos com luz que segue o mouse", "tipo": "fundo", "temas": ("claro", "escuro"), "origem": "próprio",
        "uso": "fundo do topo (div absoluta atrás do conteúdo)",
        "html": '<div class="m-pontos" aria-hidden="true"></div>',
        "css": (
            ".m-pontos{position:absolute;inset:0;z-index:0;pointer-events:none;"
            "background-image:radial-gradient(color-mix(in srgb,var(--m-texto,#111) 25%,transparent) 1px,transparent 1.6px);background-size:22px 22px;"
            "-webkit-mask-image:radial-gradient(ellipse 75% 65% at 50% 40%,#000 30%,transparent 78%);mask-image:radial-gradient(ellipse 75% 65% at 50% 40%,#000 30%,transparent 78%)}"
            ".m-pontos::after{content:'';position:absolute;inset:0;background:radial-gradient(260px circle at var(--mx,50%) var(--my,40%),"
            "color-mix(in srgb,var(--m-acento,#c9a35b) 40%,transparent),transparent 70%)}"
        ),
        "js": (
            "document.querySelectorAll('.m-pontos').forEach(el=>{if(!matchMedia('(pointer:fine)').matches)return;let f=0;"
            "el.parentElement.addEventListener('pointermove',e=>{if(f)return;f=requestAnimationFrame(()=>{f=0;const r=el.getBoundingClientRect();"
            "el.style.setProperty('--mx',(e.clientX-r.left)+'px');el.style.setProperty('--my',(e.clientY-r.top)+'px')})})});"
        ),
    },
    # ================================================================== título
    "palavras_rotativas": {
        "nome": "Palavra do título que troca", "tipo": "titulo", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "no h1: a palavra de destaque troca entre 3-4 serviços/áreas REAIS do cliente (data-palavras separadas por |), na cor de acento",
        "html": '<span class="m-rotativa" data-palavras="divórcio|guarda|pensão|aposentadoria"><span>divórcio</span></span>',
        "css": (
            _aviso("Word Rotate", _MU) +
            ".m-rotativa{display:inline-grid;vertical-align:bottom;overflow:hidden;color:var(--m-acento,#c9a35b);padding:.04em 0 .1em}"
            ".m-rotativa>span{grid-area:1/1;transition:transform .35s ease-out,opacity .35s ease-out}"
            ".m-rotativa>span.sai{transform:translateY(60%);opacity:0}.m-rotativa>span.entra{transform:translateY(-60%);opacity:0}"
        ),
        "js": (
            "document.querySelectorAll('.m-rotativa').forEach(el=>{" + _RM + "const ps=(el.dataset.palavras||'').split('|').map(s=>s.trim()).filter(Boolean);"
            "if(ps.length<2||RM)return;let i=0;setInterval(()=>{if(document.hidden)return;i=(i+1)%ps.length;const velho=el.lastElementChild;"
            "const novo=document.createElement('span');novo.textContent=ps[i];novo.className='entra';el.appendChild(novo);"
            "requestAnimationFrame(()=>requestAnimationFrame(()=>{novo.className='';velho.className='sai'}));setTimeout(()=>velho.remove(),450)},2500)});"
        ),
    },
    "texto_aurora": {
        "nome": "Palavra de destaque com degradê que flui", "tipo": "titulo", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "na palavra de destaque do h1 (span com a classe); só se primária e acento tiverem bom contraste com o fundo do topo",
        "html": '<span class="m-aurora-texto">de confiança</span>',
        "css": (
            _aviso("Aurora Text", _MU) +
            ".m-aurora-texto{background-image:linear-gradient(135deg,var(--m-acento,#c9a35b),var(--m-primaria,#1d4ed8),var(--m-acento,#c9a35b),var(--m-primaria,#1d4ed8));"
            "background-size:200% auto;-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;color:transparent;"
            "animation:m-aurora-texto 10s ease-in-out infinite}"
            "@keyframes m-aurora-texto{0%,100%{background-position:0% 50%}50%{background-position:100% 50%}}"
            "@media (prefers-reduced-motion:reduce){.m-aurora-texto{animation:none}}"
        ),
        "js": "",
    },
    "texto_reluz": {
        "nome": "Reluz que passa pelo rótulo/subtítulo", "tipo": "titulo", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "no rótulo pequeno acima do h1 (ex.: \"ADVOCACIA EM GOIÂNIA\") ou no subtítulo",
        "html": '<p class="m-reluz">Advocacia em Goiânia / GO</p>',
        "css": (
            _aviso("Animated Shiny Text", _MU) +
            ".m-reluz{--rw:120px;color:color-mix(in srgb,currentColor 72%,transparent);"
            "background:linear-gradient(90deg,transparent,color-mix(in srgb,var(--m-texto,#111) 85%,transparent) 50%,transparent) 0 0/var(--rw) 100% no-repeat;"
            "-webkit-background-clip:text;background-clip:text;animation:m-reluz 8s infinite}"
            "@keyframes m-reluz{0%,90%,100%{background-position:calc(-100% - var(--rw)) 0}30%,60%{background-position:calc(100% + var(--rw)) 0}}"
            "@media (prefers-reduced-motion:reduce){.m-reluz{animation:none}}"
        ),
        "js": "",
    },
    "sublinhado_desenhado": {
        "nome": "Sublinhado à mão que se desenha", "tipo": "titulo", "temas": ("claro", "escuro"), "origem": "próprio",
        "uso": "em volta da palavra de destaque do h1 (ou de um h2 importante)",
        "html": ('<span class="m-sublinha">humano<svg viewBox="0 0 200 12" preserveAspectRatio="none" aria-hidden="true">'
                 '<path d="M2 9 C 50 2, 120 2, 198 7"/></svg></span>'),
        "css": (
            ".m-sublinha{position:relative;white-space:nowrap}"
            ".m-sublinha svg{position:absolute;left:0;bottom:-.2em;width:100%;height:.38em;overflow:visible}"
            ".m-sublinha path{fill:none;stroke:var(--m-acento,#c9a35b);stroke-width:3;stroke-linecap:round;vector-effect:non-scaling-stroke;"
            "stroke-dasharray:400;stroke-dashoffset:0}"
            ".js .m-sublinha path{stroke-dashoffset:400;transition:stroke-dashoffset 1.2s cubic-bezier(.2,.7,.2,1) .5s}"
            ".js .m-sublinha.on path{stroke-dashoffset:0}"
            "@media (prefers-reduced-motion:reduce){.js .m-sublinha path{stroke-dashoffset:0;transition:none}}"
        ),
        "js": (
            "(()=>{const io=new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting||e.boundingClientRect.top<0){e.target.classList.add('on');io.unobserve(e.target)}}));"
            "document.querySelectorAll('.m-sublinha').forEach(el=>io.observe(el))})();"
        ),
    },
    # ================================================================== cartões
    "cartao_magico": {
        "nome": "Cartões com luz e borda que seguem o mouse", "tipo": "cartoes", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "nos cartões de áreas/serviços (classe m-magico em cada cartão; o cartão mantém o próprio fundo e border-radius)",
        "html": '<article class="m-magico">…conteúdo do cartão…</article>',
        "css": (
            _aviso("Magic Card", _MU) +
            ".m-magico{position:relative;isolation:isolate;overflow:hidden;--x:-200px;--y:-200px}"
            ".m-magico::before{content:'';position:absolute;inset:0;z-index:-1;background:radial-gradient(200px circle at var(--x) var(--y),"
            "color-mix(in srgb,var(--m-acento,#c9a35b) 20%,transparent),transparent 100%);opacity:0;transition:opacity .3s}"
            ".m-magico::after{content:'';position:absolute;inset:0;border-radius:inherit;padding:1px;pointer-events:none;"
            "background:radial-gradient(200px circle at var(--x) var(--y),var(--m-acento,#c9a35b),var(--m-primaria,#1d4ed8),transparent 100%);"
            + _MASCARA_BORDA + "}"
            ".m-magico:hover::before{opacity:.8}"
        ),
        "js": (
            "document.querySelectorAll('.m-magico').forEach(el=>{el.addEventListener('pointermove',e=>{const r=el.getBoundingClientRect();"
            "el.style.setProperty('--x',(e.clientX-r.left)+'px');el.style.setProperty('--y',(e.clientY-r.top)+'px')});"
            "el.addEventListener('pointerleave',()=>{el.style.setProperty('--x','-200px');el.style.setProperty('--y','-200px')})});"
        ),
    },
    "cartao_cantoneiras": {
        "nome": "Cartões com cantoneiras (visor) que crescem no hover", "tipo": "cartoes", "temas": ("claro", "escuro"), "origem": _CS,
        "uso": "nos cartões de áreas/diferenciais ou em volta de uma imagem (classe m-cantos; o JS põe as 4 cantoneiras)",
        "html": '<article class="m-cantos">…conteúdo do cartão…</article>',
        "css": (
            _aviso("Corner Frame", _CS) +
            ".m-cantos{position:relative}"
            ".m-canto{position:absolute;width:var(--m-canto,14px);height:var(--m-canto,14px);border:0 solid var(--m-acento,#c9a35b);pointer-events:none;"
            "transition:width .45s cubic-bezier(.2,.7,.2,1),height .45s cubic-bezier(.2,.7,.2,1)}"
            ".m-canto.tl{top:8px;left:8px;border-top-width:2px;border-left-width:2px}.m-canto.tr{top:8px;right:8px;border-top-width:2px;border-right-width:2px}"
            ".m-canto.bl{bottom:8px;left:8px;border-bottom-width:2px;border-left-width:2px}.m-canto.br{bottom:8px;right:8px;border-bottom-width:2px;border-right-width:2px}"
            ".m-cantos:hover>.m-canto{width:calc(var(--m-canto,14px)*2.2);height:calc(var(--m-canto,14px)*2.2)}"
        ),
        "js": (
            "document.querySelectorAll('.m-cantos').forEach(el=>['tl','tr','bl','br'].forEach(c=>{const s=document.createElement('span');"
            "s.className='m-canto '+c;s.setAttribute('aria-hidden','true');el.appendChild(s)}));"
        ),
    },
    "cartao_inclinado": {
        "nome": "Cartões que inclinam em 3D com reflexo", "tipo": "cartoes", "temas": ("claro", "escuro"), "origem": "próprio",
        "uso": "nos cartões de áreas/serviços ou de diferenciais (classe m-tilt em cada cartão)",
        "html": '<article class="m-tilt">…conteúdo do cartão…</article>',
        "css": (
            ".m-tilt{position:relative;transform:perspective(900px) rotateX(var(--rx,0deg)) rotateY(var(--ry,0deg));transition:transform .5s cubic-bezier(.2,.7,.2,1)}"
            ".m-tilt::after{content:'';position:absolute;inset:0;border-radius:inherit;pointer-events:none;opacity:0;transition:opacity .3s;"
            "background:radial-gradient(300px circle at var(--x,50%) var(--y,50%),rgba(255,255,255,.18),transparent 60%)}"
            ".m-tilt:hover::after{opacity:1}.m-tilt:hover{transition:transform .12s linear}"
        ),
        "js": (
            "(()=>{if(!matchMedia('(pointer:fine)').matches||matchMedia('(prefers-reduced-motion: reduce)').matches)return;"
            "document.querySelectorAll('.m-tilt').forEach(el=>{el.addEventListener('pointermove',e=>{const r=el.getBoundingClientRect();"
            "const px=(e.clientX-r.left)/r.width,py=(e.clientY-r.top)/r.height;el.style.setProperty('--ry',((px-.5)*10)+'deg');"
            "el.style.setProperty('--rx',((.5-py)*8)+'deg');el.style.setProperty('--x',px*100+'%');el.style.setProperty('--y',py*100+'%')});"
            "el.addEventListener('pointerleave',()=>{el.style.setProperty('--rx','0deg');el.style.setProperty('--ry','0deg')})})})();"
        ),
    },
    # ================================================================== extras
    "borda_brilho": {
        "nome": "Borda com brilho que percorre", "tipo": "extra", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "dentro de UM bloco de destaque com position:relative e border-radius (ex.: cartão da chamada final)",
        "html": '<div class="m-borda-brilho" aria-hidden="true"></div>',
        "css": (
            _aviso("Shine Border", _MU) +
            ".m-borda-brilho{position:absolute;inset:0;border-radius:inherit;pointer-events:none;padding:1.5px;"
            "background-image:radial-gradient(transparent,transparent,var(--m-acento,#c9a35b),var(--m-primaria,#1d4ed8),transparent,transparent);"
            "background-size:300% 300%;" + _MASCARA_BORDA + "animation:m-borda-brilho 14s linear infinite;will-change:background-position}"
            "@keyframes m-borda-brilho{0%{background-position:0% 0%}50%{background-position:100% 100%}100%{background-position:0% 0%}}"
            "@media (prefers-reduced-motion:reduce){.m-borda-brilho{animation:none}}"
        ),
        "js": "",
    },
    "feixe_borda": {
        "nome": "Cometa de luz que corre pela borda", "tipo": "extra", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "dentro de UM cartão/bloco de destaque com position:relative e border-radius",
        "html": '<div class="m-feixe-borda" aria-hidden="true"><i></i></div>',
        "css": (
            _aviso("Border Beam", _MU) +
            ".m-feixe-borda{position:absolute;inset:0;border-radius:inherit;pointer-events:none;border:1.5px solid transparent;"
            "-webkit-mask:linear-gradient(transparent,transparent) padding-box,linear-gradient(#000,#000) border-box;-webkit-mask-composite:source-in;"
            "mask:linear-gradient(transparent,transparent) padding-box intersect,linear-gradient(#000,#000) border-box}"
            ".m-feixe-borda i{position:absolute;width:70px;aspect-ratio:1;background:linear-gradient(to left,var(--m-acento,#c9a35b),var(--m-primaria,#1d4ed8),transparent);"
            "offset-path:rect(0 auto auto 0 round 70px);animation:m-feixe-borda 6s linear infinite}"
            "@keyframes m-feixe-borda{from{offset-distance:0%}to{offset-distance:100%}}"
            "@supports not (offset-path:rect(0 auto auto 0)){.m-feixe-borda{display:none}}"
            "@media (prefers-reduced-motion:reduce){.m-feixe-borda{display:none}}"
        ),
        "js": "",
    },
    "borda_viva": {
        "nome": "Moldura com luz girando em volta", "tipo": "extra", "temas": ("claro", "escuro"), "origem": _CS,
        "uso": "em volta de UM bloco de destaque: .m-borda-viva por fora (com o border-radius) e o conteúdo dentro de .m-borda-viva-conteudo (que leva o fundo do cartão)",
        "html": '<div class="m-borda-viva"><div class="m-borda-viva-conteudo">…bloco de destaque…</div></div>',
        "css": (
            _aviso("Animated Border", _CS) +
            ".m-borda-viva{position:relative;isolation:isolate;overflow:hidden;padding:1.5px;border-radius:16px;"
            "background:color-mix(in srgb,var(--m-texto,#111) 12%,transparent)}"
            ".m-borda-viva-luz{position:absolute;top:50%;left:50%;width:200%;aspect-ratio:1;margin:-100% 0 0 -100%;pointer-events:none;"
            "background:conic-gradient(from 0deg,transparent 0 62%,var(--m-acento,#c9a35b) 82%,transparent 96%);animation:m-gira 6s linear infinite}"
            ".m-borda-viva-conteudo{position:relative;border-radius:inherit;background:var(--m-fundo,#fff);height:100%}"
            ".m-borda-viva.m-pausa .m-borda-viva-luz{animation-play-state:paused}"
            "@keyframes m-gira{to{transform:rotate(360deg)}}"
            "@media (prefers-reduced-motion:reduce){.m-borda-viva-luz{animation:none}}"
        ),
        "js": (
            "document.querySelectorAll('.m-borda-viva').forEach(el=>{const l=document.createElement('span');l.className='m-borda-viva-luz';"
            "l.setAttribute('aria-hidden','true');el.prepend(l);new IntersectionObserver(e=>el.classList.toggle('m-pausa',!e[0].isIntersecting),{rootMargin:'100px'}).observe(el)});"
        ),
    },
    "faixa_infinita": {
        "nome": "Faixa infinita com as áreas (marquee)", "tipo": "extra", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "uma faixa logo abaixo do topo ou entre seções, com as áreas/serviços REAIS do cliente",
        "html": ('<div class="m-faixa" aria-label="Áreas de atuação"><div class="m-faixa-grupo">'
                 '<span>Divórcio</span><span>Guarda</span><span>Pensão</span><span>Aposentadoria</span></div></div>'),
        "css": (
            _aviso("Marquee", _MU) +
            ".m-faixa{--gap:3rem;--dur:40s;display:flex;gap:var(--gap);overflow:hidden;padding:1.1rem 0;"
            "-webkit-mask-image:linear-gradient(90deg,transparent,#000 10%,#000 90%,transparent);mask-image:linear-gradient(90deg,transparent,#000 10%,#000 90%,transparent)}"
            ".m-faixa-grupo{display:flex;flex-shrink:0;justify-content:space-around;gap:var(--gap);animation:m-faixa var(--dur) linear infinite}"
            ".m-faixa:hover .m-faixa-grupo{animation-play-state:paused}"
            ".m-faixa-grupo span{white-space:nowrap;font-size:clamp(1.1rem,2.4vw,1.6rem);display:flex;align-items:center;gap:var(--gap)}"
            ".m-faixa-grupo span::after{content:'✦';color:var(--m-acento,#c9a35b);font-size:.8em}"
            "@keyframes m-faixa{from{transform:translateX(0)}to{transform:translateX(calc(-100% - var(--gap)))}}"
            "@media (prefers-reduced-motion:reduce){.m-faixa{flex-wrap:wrap}.m-faixa-grupo{animation:none;flex-wrap:wrap}.m-faixa-grupo[aria-hidden]{display:none}}"
        ),
        "js": (
            "document.querySelectorAll('.m-faixa').forEach(f=>{const g=f.querySelector('.m-faixa-grupo');if(!g)return;"
            "for(let i=0;i<3;i++){const c=g.cloneNode(true);c.setAttribute('aria-hidden','true');f.appendChild(c)}});"
        ),
    },
    "botao_cintilante": {
        "nome": "Botão principal com faísca correndo pela borda", "tipo": "extra", "temas": ("claro", "escuro"), "origem": _MU,
        "uso": "no botão principal de WhatsApp do topo e no da chamada final (classe m-cintilante junto das classes do botão; --bg = cor do botão, verde #22C55E)",
        "html": '<a class="btn m-cintilante" style="--bg:#22C55E" href="https://wa.me/">Fale no WhatsApp</a>',
        "css": (
            _aviso("Shimmer Button", _MU) +
            ".m-cintilante{--spread:90deg;--speed:3s;--cut:.15em;position:relative;z-index:0;overflow:hidden;background:var(--bg,#22C55E);"
            "box-shadow:inset 0 -8px 10px #ffffff1f;transition:box-shadow .3s,transform .3s}"
            ".m-cintilante:hover{box-shadow:inset 0 -6px 10px #ffffff3f}.m-cintilante:active{transform:translateY(1px)}"
            ".m-faisca-caixa{position:absolute;inset:0;z-index:-3;overflow:visible;filter:blur(2px);container-type:size;pointer-events:none}"
            ".m-faisca{position:absolute;inset:0;height:100cqh;aspect-ratio:1;animation:m-faisca-desliza var(--speed) ease-in-out infinite alternate}"
            ".m-faisca::before{content:'';position:absolute;inset:-100%;background:conic-gradient(from calc(270deg - (var(--spread)*.5)),transparent 0,"
            "var(--m-faisca-cor,#fff) var(--spread),transparent var(--spread));animation:m-faisca-gira calc(var(--speed)*2) linear infinite}"
            ".m-cintilante-fundo{position:absolute;inset:var(--cut);z-index:-2;border-radius:inherit;background:var(--bg,#22C55E);pointer-events:none}"
            "@keyframes m-faisca-desliza{to{transform:translate(calc(100cqw - 100%),0)}}"
            "@keyframes m-faisca-gira{0%{transform:rotate(0)}15%,35%{transform:rotate(90deg)}65%,85%{transform:rotate(270deg)}100%{transform:rotate(360deg)}}"
            "@media (prefers-reduced-motion:reduce){.m-faisca-caixa{display:none}}"
        ),
        "js": (
            "document.querySelectorAll('.m-cintilante').forEach(b=>{const c=document.createElement('span');c.className='m-faisca-caixa';"
            "c.innerHTML='<span class=\"m-faisca\"></span>';const f=document.createElement('span');f.className='m-cintilante-fundo';"
            "c.setAttribute('aria-hidden','true');f.setAttribute('aria-hidden','true');b.prepend(f);b.prepend(c)});"
        ),
    },
    "revelar_imagem": {
        "nome": "Imagens que se revelam como cortina, com zoom", "tipo": "extra", "temas": ("claro", "escuro"), "origem": "próprio",
        "uso": "nas molduras de imagem (div.m-revela em volta do <img>); não use no topo se ele já tiver animação de abertura própria",
        "html": '<div class="m-revela"><img src="…" alt="…"></div>',
        "css": (
            ".m-revela{overflow:hidden}.m-revela img{display:block;width:100%;height:100%;object-fit:cover}"
            ".js .m-revela{clip-path:inset(0 0 100% 0);transition:clip-path 1.1s cubic-bezier(.7,0,.2,1)}"
            ".js .m-revela img{transform:scale(1.18);transition:transform 1.6s cubic-bezier(.2,.7,.2,1)}"
            ".js .m-revela.on{clip-path:inset(0 0 0 0)}.js .m-revela.on img{transform:none}"
            "@media (prefers-reduced-motion:reduce){.js .m-revela{clip-path:none;transition:none}.js .m-revela img{transform:none}}"
        ),
        # Sem IntersectionObserver: o Chrome considera "fora da tela" um alvo escondido pelo próprio clip-path.
        "js": (
            "(()=>{let els=[...document.querySelectorAll('.m-revela')],f=0;function v(){f=0;els=els.filter(el=>{"
            "if(el.getBoundingClientRect().top<innerHeight*.88){el.classList.add('on');return false}return true});"
            "if(!els.length)removeEventListener('scroll',r)}function r(){if(!f)f=requestAnimationFrame(v)}"
            "addEventListener('scroll',r,{passive:true});addEventListener('resize',r);v()})();"
        ),
    },
    "linha_tempo": {
        "nome": "Linha do tempo que se preenche com a rolagem", "tipo": "extra", "temas": ("claro", "escuro"), "origem": "próprio",
        "uso": "na seção \"como funciona\" (3-4 passos em lista vertical)",
        "html": ('<ol class="m-linha"><i class="m-linha-progresso" aria-hidden="true"></i>'
                 '<li class="m-linha-item"><h3>Conversa inicial</h3><p>…</p></li><li class="m-linha-item"><h3>Análise do caso</h3><p>…</p></li></ol>'),
        "css": (
            ".m-linha{position:relative;list-style:none;margin:0;padding:0 0 0 2.4rem}"
            ".m-linha::before{content:'';position:absolute;left:.6rem;top:.4rem;bottom:.4rem;width:2px;background:color-mix(in srgb,var(--m-texto,#111) 14%,transparent)}"
            ".m-linha-progresso{position:absolute;left:.6rem;top:.4rem;bottom:.4rem;width:2px;background:var(--m-acento,#c9a35b);transform-origin:top;transform:scaleY(var(--p,1))}"
            ".js .m-linha-progresso{transform:scaleY(var(--p,0))}"
            ".m-linha-item{position:relative;padding:0 0 2.2rem}"
            ".m-linha-item::before{content:'';position:absolute;left:-2.2rem;top:.35rem;width:.85rem;height:.85rem;border-radius:50%;"
            "border:2px solid var(--m-acento,#c9a35b);background:var(--m-fundo,#fff);transition:background .4s,transform .4s}"
            ".m-linha-item.on::before{background:var(--m-acento,#c9a35b);transform:scale(1.15)}"
        ),
        "js": (
            "document.querySelectorAll('.m-linha').forEach(l=>{const itens=l.querySelectorAll('.m-linha-item');let f=0;"
            "function at(){f=0;const r=l.getBoundingClientRect(),lim=innerHeight*.6;const p=Math.min(1,Math.max(0,(lim-r.top)/r.height));"
            "l.style.setProperty('--p',p);itens.forEach(it=>it.classList.toggle('on',it.getBoundingClientRect().top<lim))}"
            "addEventListener('scroll',()=>{if(!f)f=requestAnimationFrame(at)},{passive:true});at()});"
        ),
    },
}

TIPOS = ("fundo", "titulo", "cartoes", "extra")


def escolher_efeitos(previa_id: int, tema: str | None = None, extras: int = 2) -> list[str]:
    """1 fundo (que combine com o tema), 1 de título, 1 de cartões e `extras` extras; estável por prévia (Refazer repete)."""
    rnd = random.Random(previa_id * 7919 + 17)
    escolha = []
    for tipo in TIPOS:
        opcoes = sorted(k for k, e in EFEITOS.items() if e["tipo"] == tipo and (tema is None or tema in e["temas"]))
        n = extras if tipo == "extra" else 1
        escolha += rnd.sample(opcoes, min(n, len(opcoes)))
    return escolha


def bloco_efeitos(ids: list[str]) -> str:
    """Trecho do prompt com o código pronto de cada efeito escolhido."""
    partes = []
    for i in ids:
        e = EFEITOS[i]
        partes.append(
            f"### {i}: {e['nome']}\nONDE: {e['uso']}\nHTML (modelo; troque o texto pelo do cliente): {e['html']}\n"
            f"CSS: {e['css']}\n" + (f"JS: {e['js']}\n" if e["js"] else "JS: (nenhum)\n")
        )
    return (
        "- EFEITOS PRONTOS DA BIBLIOTECA (obrigatório usar TODOS os listados, cada um no lugar indicado): defina no :root as "
        "variáveis --m-primaria, --m-acento, --m-fundo e --m-texto com as cores da paleta desta prévia; copie o CSS para o "
        "<style> (com o comentário de origem) e o JS para o <script> do fim, como estão (pode ajustar só tamanhos e seletores "
        "para encaixar no layout; não remova as proteções de prefers-reduced-motion nem as regras com .js). Eles se somam ao "
        "movimento já pedido.\n\n" + "\n".join(partes)
    )
