import {
  Scene, WebGLRenderer, PerspectiveCamera, Group, Mesh, ShaderMaterial,
  Vector3, SphereGeometry, TorusGeometry, CylinderGeometry, TubeGeometry,
  CatmullRomCurve3, BufferGeometry, Float32BufferAttribute, AdditiveBlending,
} from 'three';

// Sculpted shells use a superellipsoid profile. Reuse the same meshes for all expressions.
function shell(power) {
  const positions = [], index = [];
  const pow = n => Math.sign(n)*Math.abs(n)**power;
  for(let j=0;j<=28;j++) {
    const p = (j/28-.5)*Math.PI;
    for(let i=0;i<=48;i++) {
      const u = Math.PI*2*i/48;
      positions.push(pow(Math.sin(u)*Math.cos(p)), pow(Math.sin(p)), pow(Math.cos(u)*Math.cos(p)));
      if(i && j) {
        const k = i+49*j;
        index.push(k-50,k-49,k,k-50,k,k-1);
      }
    }
  }
  const shape=new BufferGeometry();
  shape.setAttribute('position',new Float32BufferAttribute(positions,3));
  shape.setIndex(index);
  shape.computeVertexNormals();
  const normals=shape.attributes.normal;
  for(let j=0;j<=28;j++) {
    const a=j*49,b=a+48;
    const y=(normals.getY(a)+normals.getY(b))*.5;
    const z=(normals.getZ(a)+normals.getZ(b))*.5;
    normals.setXYZ(a,0,y,z);
    normals.setXYZ(b,0,y,z);
  }
  return shape;
}

const vertexShader = `
  varying vec3 N,V;
  void main() {
    vec4 p=modelViewMatrix*vec4(position,1.);
    N=normalMatrix*normal; V=-p.xyz;
    gl_Position=projectionMatrix*p;
  }`;
// Broad studio softboxes, two narrow edge lights and a dark ground reflection.
// The shader does not need image based lighting, shadows or a post-processing pass.
const fragmentShader = `
  varying vec3 N,V;
  uniform vec3 paint;
  uniform float gloss,emit,opacity;
  void main() {
    vec3 n=normalize(N), v=normalize(V);
    vec3 r=reflect(-v,n);
    float fresnel=pow(1.-max(0.,dot(n,v)),2.5);
    float mainLight=max(dot(n,normalize(vec3(-.5,.8,.64))),0.);
    vec3 col=paint*(vec3(.4,.41,.54)+mainLight*vec3(.63,.59,.5)+n.y*.12);
    col+=vec3(.99,.48,.34)*pow(max(dot(n,normalize(vec3(-.9,.18,-.25))),0.),3.)*.87;
    col+=vec3(.28,.58,1.)*pow(max(dot(n,normalize(vec3(.9,.12,-.25))),0.),2.4);
    col+=vec3(.64,.6,.98)*fresnel*.71;
    col+=vec3(.2,.46,.93)*smoothstep(.56,1.,-n.y)*.74;
    vec3 strip=(r-vec3(-.52,.68,.52))*vec3(1.3,3.,1.1);
    col+=gloss*vec3(.95,.98,1.)*(.78*exp(-dot(strip,strip)*3.2)+
          .18*smoothstep(.2,.86,r.y)+.5*pow(max(dot(r,normalize(vec3(.6,.6,-.55))),0.),24.));
    col+=gloss*vec3(.28,.4,.76)*exp(-pow(abs(r.y+.66)*9.,2.))*.45;
    gl_FragColor=vec4(mix(col,paint,emit),opacity);
  }`;

export function createPilot(canvas) {
  const gl=canvas.getContext('webgl2',{alpha:true,antialias:true,premultipliedAlpha:false});
  if(!gl) return null;
  const renderer=new WebGLRenderer({canvas,context:gl,alpha:true,premultipliedAlpha:false});
  const scene=new Scene();
  const camera=new PerspectiveCamera(30,1,.1,40);
  camera.position.z=9.6;
  const rgb=hex=>new Vector3((hex>>16)/255,((hex>>8)&255)/255,(hex&255)/255);
  const surface=(color,gloss=.6,emit=0,alpha=1)=>new ShaderMaterial({
    uniforms:{paint:{value:rgb(color)},gloss:{value:gloss},emit:{value:emit},opacity:{value:alpha}},
    vertexShader,fragmentShader,transparent:alpha<1,depthWrite:alpha===1,
    ...(alpha<1 ? {blending:AdditiveBlending} : {})
  });
  const porcelain=surface(0xd2d7f4), metal=surface(0x535b85,1), rim=surface(0x979bbe,1);
  const ink=surface(0x131934,.68), glass=surface(0x101532,.62);
  const accent=surface(0x6960eb,.79), gold=surface(0xff8939), led=surface(0x6cfaff,0,1);
  const haze=surface(0x479dff,0,1,.24), core=surface(0xd5ffff,0,1);
  const ball=new SphereGeometry(1,36,22), rounded=shell(.76), visor=shell(.7);
  function group(parent,x=0,y=0,z=0) {
    const g=new Group();
    g.position.set(x,y,z); parent.add(g);
    return g;
  }
  function mesh(parent,g,mat,x,y,z,w=1,h=w,d=w) {
    const m=new Mesh(g,mat);
    m.position.set(x,y,z);
    m.scale.set(w,h,d);
    parent.add(m);
    return m;
  }
  function hoop(parent,mat,x,y,z,r,thick) {
    return mesh(parent,new TorusGeometry(r,thick,8,48),mat,x,y,z);
  }
  const pi=Math.PI;
  const bot=group(scene), head=group(bot,0,.54,0), body=group(bot,0,-.8,0);
  mesh(head,rounded,porcelain,0,0,0,1.25,.97,.998);
  mesh(head,visor,metal,0,-.045,.515,1.194,.836,.685);
  mesh(head,visor,ink,0,-.05,.572,1.16,.8,.68);
  mesh(head,visor,glass,0,-.05,.623,1.135,.764,.67);
  const arms=[],eyes=[],ears=[];
  for(const side of [-1,1]) {
    const ear=group(head,side*1.17,-.015,-.07);
    ear.rotation.y=side*pi/2;
    ears.push(ear);
    mesh(ear,ball,ink,0,0,0,.54,.54,.29);
    mesh(ear,ball,accent,0,0,.12,.493,.493,.245);
    hoop(ear,rim,0,0,.29,.35,.04);
    mesh(ear,ball,ink,0,0,.29,.332,.332,.1);
    hoop(ear,led,0,0,.367,.25,.026);
    mesh(ear,ball,metal,0,0,.36,.185,.185,.06);
    mesh(ear,ball,led,0,0,.42,.05);
    const aerial=group(ear,0,.35,0);
    aerial.rotation.x=.26;
    aerial.rotation.z=side*.28;
    mesh(aerial,rounded,metal,0,.23,0,.064,.37,.068);
    mesh(aerial,rounded,porcelain,0,.5,0,.096,.25,.092);
    mesh(aerial,ball,led,0,.74,0,.078);
    mesh(aerial,ball,haze,0,.74,0,.145);

    const eye=group(head,side*.435,-.047,1.291);
    eye.rotation.y=side*.16;
    const line=mesh(eye,rounded,led,0,0,0,.102,.229,.047);
    const glow=mesh(eye,rounded,haze,0,0,0,.162,.269,.056);
    const smileCurve=new CatmullRomCurve3([new Vector3(-.16,-.045,0),new Vector3(0,.106,.012),new Vector3(.16,-.045,0)]);
    const smile=mesh(eye,new TubeGeometry(smileCurve,18,.047,8,false),led,0,0,0);
    eyes.push({eye,line,glow,smile});
    for(let i=0;i<3;i++) {
      const blush=mesh(head,ball,gold,side*(.65+i*.068),-.31,1.197-i*.026,.018,.046,.017);
      blush.rotation.z=-.32;
    }
    const shoulder=group(body,side*.8,.13,0);
    arms.push(shoulder);
    mesh(shoulder,ball,ink,0,0,0,.261);
    mesh(shoulder,rounded,porcelain,0,-.3,0,.283,.49,.346);
    mesh(shoulder,rounded,accent,0,-.65,0,.249,.13,.289);
    mesh(shoulder,ball,metal,0,-.79,0,.171,.16,.236);
    mesh(shoulder,ball,led,side*.28,-.302,0,.027,.112,.066);
    mesh(body,rounded,metal,side*.41,.1,-.57,.32,.55,.32);
  }
  mesh(body,ball,ink,0,.47,0,.63,.29,.55);
  mesh(body,rounded,porcelain,0,-.02,0,.761,.623,.637);
  mesh(body,ball,accent,0,-.5,0,.604,.236,.52);
  mesh(body,ball,ink,0,-.61,0,.481,.229,.431);
  hoop(body,led,0,-.755,0,.345,.037).rotation.x=pi/2;
  mesh(body,ball,metal,0,.03,.599,.32,.32,.085);
  mesh(body,ball,ink,0,.03,.651,.267,.267,.066);
  hoop(body,led,0,.03,.701,.173,.016);
  const orbit=hoop(body,core,0,.03,.723,.24,.013);
  orbit.scale.y=.36; orbit.rotation.z=.48;
  mesh(body,ball,led,0,.03,.738,.056);
  const plume=group(body,0,-.74,0);
  mesh(plume,new CylinderGeometry(.263,.05,.51,24),haze,0,-.255,0);
  mesh(plume,ball,haze,0,-.14,0,.222,.29,.222);
  mesh(plume,ball,core,0,-.092,0,.198,.179,.198);
  const colors=[[0x7369ee,0x69faff],[0x198877,0x87ffd4],[0xe15c44,0xffdf8b]];
  let size=0;
  return function draw({time, yaw, pitch, roll, lift, wave, closed, happy, theme, zoom=1}) {
    const target=Math.min(1080,Math.round(canvas.clientWidth*devicePixelRatio));
    if(target>0 && target!==size) { size=target; renderer.setSize(size,size,false); }
    accent.uniforms.paint.value.copy(rgb(colors[theme][0]));
    led.uniforms.paint.value.copy(rgb(colors[theme][1]));
    bot.rotation.set(pitch,yaw,roll,'YXZ');
    bot.position.y=lift;
    bot.scale.setScalar(zoom);
    head.rotation.y=Math.sin(time*.88)*.14;
    head.rotation.z=.06*Math.cos(time*1.3)-.16*wave;
    head.rotation.x=Math.sin(time*1.2)*.055;
    plume.scale.y=.72+.2*Math.cos(time*17)+.1*Math.sin(time*29);
    arms.forEach((arm,i)=>{
      const s=i*2-1;
      arm.rotation.z=s*(.28+.13*Math.cos(time*2.1)+wave*(i ? 1.84+.4*Math.sin(time*12) : .51));
      arm.rotation.x=-.22-wave*.34;
      ears[i].rotation.x=.1*Math.cos(time*1.3+i);
    });
    eyes.forEach(({eye,line,glow,smile})=>{
      smile.visible=happy;
      line.visible=glow.visible=!happy;
      eye.scale.y=closed?.105:1;
    });
    renderer.render(scene,camera);
  };
}


