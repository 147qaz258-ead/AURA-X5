// Called from a local browser page with ui_web served at the root. The CPU-only
// path can then show the same poses without creating a WebGL context on the X5.
export async function bake() {
  const { createPilot } = await import('/pilot.js');
  const c = document.createElement('canvas');
  c.style.cssText='width:384px;position:fixed;left:150vw;height:384px';
  document.body.append(c);
  const pilot = createPilot(c);
  const sheet = document.createElement('canvas');
  sheet.width = 8 * 320;
  sheet.height = 5 * 320;
  const ctx = sheet.getContext('2d');
  for (let frame=0; frame<40; frame++) {
    const action = frame>=32;
    pilot({
      time:action ? (frame-32)*.26 : 0,
      yaw:action ? .24 : frame*Math.PI/16, pitch:.04, roll:.03, lift:0, theme:0,
      wave:action && frame!==39 ? 1 : 0,
      closed:frame===39, happy:action && frame!==39
    });
    ctx.drawImage(c,frame%8*320,Math.floor(frame/8)*320,320,320);
  }
  c.remove();
  return sheet.toDataURL('image/webp',.92);
}
