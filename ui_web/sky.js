// One transparent layer for all rooms. Positions are in scene pixels (800 x 480).
export function mountSky(stage, reduced) {
  const lowPower = stage.classList.contains('lite');
  const canvas = document.createElement('canvas');
  canvas.id = 'sky';
  canvas.setAttribute('aria-hidden', 'true');
  stage.prepend(canvas);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const {sin, cos, PI} = Math;
  const tau = 2 * PI;
  const pulses = [];
  let frame = 0, previous = -100;
  const glow = document.createElement('canvas');
  glow.width = glow.height = 64;
  const brush = glow.getContext('2d');
  const bloom = brush.createRadialGradient(32, 32, 0, 32, 32, 32);
  bloom.addColorStop(0, '#fffff5');
  bloom.addColorStop(.09, '#ffeabb');
  bloom.addColorStop(.26, '#ffae6866');
  bloom.addColorStop(1, '#ff9e5500');
  brush.fillStyle = bloom;
  brush.fillRect(0,0,64,64);
  function light(x,y,r,opacity) {
    ctx.globalAlpha = opacity;
    ctx.drawImage(glow,x-r,y-r,r*2,r*2);
  }
  function meteor(t, x, y, size) {
    if (t < 0 || t > 1) return;
    const u = 1 - (1 - t) ** 1.65;
    ctx.save();
    ctx.translate(x - 340*u, y + 124*u);
    ctx.rotate(-.35);
    const gradient = ctx.createLinearGradient(0,0,145*size,0);
    gradient.addColorStop(0,'#fff');
    gradient.addColorStop(.23,'#b1daffbd');
    gradient.addColorStop(1,'#bc9eff00');
    ctx.globalAlpha = sin(t * PI);
    ctx.fillStyle = gradient;
    ctx.beginPath();
    ctx.moveTo(0,-size);
    ctx.lineTo(145*size,0);
    ctx.lineTo(0,size);
    ctx.fill();
    light(0,0,13*size,ctx.globalAlpha);
    ctx.restore();
  }
  function draw(ms) {
    const t = ms / 1000;
    const w = canvas.width, h = canvas.height;
    ctx.setTransform(w/800,0,0,h/480,0,0);
    ctx.clearRect(0,0,800,480);
    ctx.globalCompositeOperation = 'lighter';
    ctx.fillStyle = '#d4e7ff';
    for (let i=0;i<88;i++) {
      const x = (i*127.39)%798;
      const y = (i*i*2.131)%208;
      const a = Math.pow(.5+.5*sin(t*(1.2+i%4*.17)+i*1.75),4);
      ctx.globalAlpha = .15 + .72*a;
      ctx.fillRect(x,y,1.3,1.3);
      if (i%6 === 1) {
        ctx.fillRect(x+.4,y-4*a,.55,8*a);
        ctx.fillRect(x-3*a,y+.4,6*a,.55);
        light(x,y,10,a*.6);
      }
    }
    // Orbiting points follow the tilt and eccentricity of the planetary rings.
    ctx.save();
    ctx.translate(250,116);
    ctx.rotate(-.32);
    for(let i=0;i<18;i++) {
      const angle = t*(.23+i%3*.05)+i*2.4;
      const x = (138+i%4*6)*cos(angle);
      if (sin(angle)<0 && Math.abs(x+18)<70) continue;
      light(x, sin(angle)*14, i%5 ? 3 : 9, .9);
    }
    ctx.restore();
    meteor((t+.26)%6.8,543,-12,1);
    meteor((t+6.58)%6.8,494,5,.6);
    meteor((t+3.1)%8,782,-3,.9);
    // Broken specular lines along the water, and drifting fireflies above the terrace.
    ctx.fillStyle = '#ffd6ae';
    for (let i=0;i<120;i++) {
      const phase = i*3.1 + 2*t;
      const x = 139+(i*53.48)%329 + 3*sin(t+i);
      const y = 320+(i*i*.813)%32;
      ctx.globalAlpha = .28 * (.5+.5*cos(phase))**3;
      ctx.fillRect(x,y,2+7*sin(i)**2,.7);
    }
    for(let i=0;i<38;i++) {
      const phase = i*57+t*(.5+i%3*.11);
      const y = (i*71 + t*(6+i%6))%244;
      light((i*131.2)%800+sin(phase)*22,477-y+7*sin(phase*.6),4+i%6, (.55+.4*cos(phase))*sin(y/244*PI));
    }
    const flight = t - Number(stage.dataset.launch);
    if (stage.classList.contains('arriving') && flight>0 && flight<2.8) {
      const ease = v => {v=Math.min(1,Math.max(0,v)); return v*v*(3-2*v);};
      for(let j=0;j<76;j++) {
        const at = flight-j*.009;
        if(at<.25 || at>2.2) continue;
        const u=ease((at-.34)/1.75), v=ease((at-1.5)/1.26);
        const strength=sin(PI*j/76)*sin(PI*(at-.25)/1.95);
        light(248+192*sin(PI*u)-56*v+sin(j*73)*j*.22,
          101+82*u+77*v+19*sin(PI*v)+15*u+cos(j*13)*j*.23,4+5*strength,strength*.9);
      }
      for(let j=0;j<84;j++) {
        const u=(flight*.76+j*.173)%1;
        const a=j*23.18;
        const r=40+560*u*u;
        const p=sin(Math.min(1,flight/2.55)*PI)**2;
        ctx.globalAlpha=.64*p*sin(u*PI);
        ctx.beginPath();
        ctx.moveTo(248+r*cos(a),103+r*sin(a));
        ctx.lineTo(248+(r+r*.13*p)*cos(a),103+(r+r*.13*p)*sin(a));
        ctx.strokeStyle=j%3 ? '#c6daff':'#ffbf83';
        ctx.lineWidth=.5+u;
        ctx.stroke();
      }
      light(248,103,154,Math.exp(-(((flight-.48)*4)**2)));
    }
    for (let i=pulses.length-1;i>=0;i--) {
      const p=pulses[i], age=(ms-p.at)/1100;
      if(age>=1) { pulses.splice(i,1); continue; }
      if(age<0) continue;
      const radius = 64 * (1-(1-age)**3);
      ctx.globalAlpha=(1-age)**4;
      ctx.strokeStyle='#b7dcff';
      ctx.beginPath(); ctx.arc(p.x,p.y,radius,0,tau); ctx.stroke();
      for(let j=0;j<18;j++) {
        const angle = tau*j/18 + age*.3;
        const r = radius * (.5+(j*1.41)%1);
        light(p.x+r*cos(angle),p.y+r*sin(angle)+28*age*age,7+5*cos(j), (1-age)**1.6);
      }
    }
  }
  function tick(time) {
    if (lowPower && !stage.classList.contains('arriving') || stage.dataset.room === 'memory') {
      ctx.clearRect(0,0,800,480);
      return;
    }
    if (time-previous >= 1000/30-1) { draw(time); previous=time; }
    frame = requestAnimationFrame(tick);
  }
  function start() {
    cancelAnimationFrame(frame);
    const resolution = Math.min(devicePixelRatio, 1920/stage.clientWidth);
    canvas.width=Math.round(stage.clientWidth*resolution);
    canvas.height=Math.round(stage.clientHeight*resolution);
    if (!document.hidden && !reduced.matches) frame=requestAnimationFrame(tick);
  }
  stage.addEventListener('launch',start);
  stage.addEventListener('sky-resume',start);
  stage.addEventListener('pointerdown', e => {
    if (lowPower || stage.dataset.room === 'memory') return;
    if (!reduced.matches && pulses.length<5) {
      pulses.push({x:e.clientX*800/stage.clientWidth,y:e.clientY*480/stage.clientHeight,at:performance.now()});
    }
  }, {passive:true});
  document.addEventListener('visibilitychange',start);
  reduced.addEventListener('change',start);
  window.addEventListener('resize',start);
  start();
}
