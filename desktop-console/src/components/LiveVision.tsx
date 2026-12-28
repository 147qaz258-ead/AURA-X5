import { useEffect, useRef, useState } from 'react';
import { getCameraSnapshotUrl, type FrameOverlay } from '../lib/auraConsole';
import type { LiveSnapshot } from '../lib/liveSnapshot';

const edges = [[0,1],[0,2],[1,3],[2,4],[5,6],[5,7],[7,9],[6,8],[8,10],[5,11],[6,12],[11,12],[11,13],[13,15],[12,14],[14,16]];
type XY = [number, number];
export function paint(ctx: CanvasRenderingContext2D, frame: FrameOverlay, layers: boolean[]) {
  const { width, height } = frame;
  function line([x,y]: XY, [u,v]: XY) {
    ctx.beginPath();
    ctx.moveTo(x,y);
    ctx.lineTo(u,v);
    ctx.stroke();
  }
  ctx.lineWidth = 1.6;
  ctx.font = 'bold 12px sans-serif';
  ctx.fillStyle = ctx.strokeStyle = '#5ce6ff';
  if (layers[0]) for (const box of frame.detections ?? []) {
    ctx.strokeRect(box.x,box.y,box.w,box.h);
    ctx.fillText(box.label + ' ' + Math.round(box.score*100) + '%',box.x,Math.max(13,box.y-4));
  }
  if (layers[1]) for (const pose of frame.poses ?? []) {
    const pts = pose.map(([x,y,s]): XY | null => s >= .4 ? [x*width,y*height] : null);
    ctx.fillStyle = ctx.strokeStyle = '#c4b5fd';
    for (const [i,j] of edges) if (pts[i] && pts[j]) line(pts[i]!,pts[j]!);
    for (const pt of pts) if (pt) {
      ctx.beginPath();
      ctx.arc(...pt,2.5,0,Math.PI*2);
      ctx.fill();
    }
    const mid = (i: number,j: number): XY | null => pts[i] && pts[j] ?
      [(pts[i]![0]+pts[j]![0])/2,(pts[i]![1]+pts[j]![1])/2] : null;
    function tilt(base: XY | null, tip: XY | null) {
      if (!base || !tip) return;
      ctx.fillStyle = ctx.strokeStyle = '#ffce71';
      line(base,tip);
      line(base,[base[0],tip[1]]);
      const deg = Math.atan2(tip[0]-base[0],base[1]-tip[1])*180/Math.PI;
      ctx.fillText(deg.toFixed(0)+'°',base[0]+3,base[1]);
    }
    tilt(mid(5,6),pts[0]);
    tilt(mid(11,12),mid(5,6));
  }
  ctx.fillStyle = ctx.strokeStyle = '#4af5bb';
  if (layers[2]) for (const {x,y,w,h,roll_deg} of frame.faces ?? []) {
    ctx.strokeRect(x,y,w,h);
    const cx = x+w/2, cy = y+h/2;
    line([cx-8,cy],[cx+8,cy]);
    line([cx,cy-8],[cx,cy+8]);
    if (roll_deg != null) {
      ctx.fillText(roll_deg+'°',x,Math.max(12,y-4));
      const dy = Math.tan(roll_deg*Math.PI/180)*w/3;
      line([cx-w/3,cy-dy],[cx+w/3,cy+dy]);
    }
  }
}

export function LiveVision({snapshot:s}: {snapshot: LiveSnapshot}) {
  const [layers,setLayers] = useState([true,true,true]);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [failed,setFailed] = useState(false);
  const frame = s.overlay.frame;
  const endpoint = s.device.endpoint;
  useEffect(() => {
    if (!frame || !s.streaming) return;
    const img = new Image();
    img.onload = () => {
      const el = canvas.current, ctx = el?.getContext('2d');
      if (!el || !ctx) return;
      el.width = frame.width;
      el.height = frame.height;
      ctx.drawImage(img,0,0,el.width,el.height);
      paint(ctx,frame,layers);
      setFailed(false);
    };
    img.onerror = () => setFailed(true);
    img.src = getCameraSnapshotUrl(endpoint) + '?frame=' + frame.seq;
    return () => { img.onload = img.onerror = null; };
  },[endpoint,frame,layers,s.streaming]);
  return <>
    <div className="lv-buttons">{['检测框 YOLO11n','姿态骨架 YOLO11n-Pose','人脸云台 YuNet'].map((name,i) =>
      <button key={name} aria-pressed={layers[i]} onClick={() => setLayers(layers.map((x,j) => i === j ? !x : x))}>{name}</button>)}</div>
    <div className="lv-image">
      {!s.streaming ? (!s.device.connected ? '未连接' : s.live?.camera?.control?.blocked ? '隐私保护中' : '相机待命 · 尚无画面') :
        !frame ? '未采集同帧画面' : <>
          <canvas key={endpoint} hidden={failed} ref={canvas} aria-label="RDK X5 实时摄像头画面"/>
          {failed && '画面未采集'}
        </>}
    </div>
  </>;
}
