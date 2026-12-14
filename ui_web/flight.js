import { createPilot } from './pilot.js?v=2';

const { sin, cos, PI } = Math;
const smooth = x => { const v = Math.min(1, Math.max(0, x)); return v * v * (3 - 2 * v); };
const ease = (t, start, length) => smooth((t - start) / length);

export function launch(stage, reduced, lite) {
  const ship = document.createElement('div');
  ship.className = 'ship';
  ship.dataset.charState = 'IDLE';
  ship.innerHTML = `<div class="landing"></div>
    <div class="voice-aura" aria-hidden="true"><span></span><span></span></div>
    <button class="pilot" data-action="pet" aria-label="和星航员互动">
      <canvas aria-hidden="true"></canvas>
    </button>
    <p class="transmission" role="status"></p>`;
  stage.append(ship);
  const canvas = ship.querySelector('canvas');
  const message = ship.querySelector('p');
  const aura = ship.querySelector('.voice-aura');

  let draw;
  if (!lite) {
    try { draw = createPilot(canvas); } catch { /* Use the locally rendered poses. */ }
  }
  function useAtlas() {
    draw = null;
    canvas.hidden = true;
    ship.classList.add('fallback');
    const atlas = new Image();
    atlas.onload = () => ship.classList.add('atlas');
    atlas.src = 'assets/scenes/poses.webp';
  }
  if (!draw) useAtlas();
  canvas.addEventListener('webglcontextlost', useAtlas);

  let flight = -100, reaction = -100, change = -100;
  let state = 'idle', charState = 'IDLE', style = 0, last = -100, oldStyle = 0;
  let lookX = 0, lookY = 0, targetX = 0, targetY = 0;
  let handGazeActive = false;
  let voiceEnergy = 0, smoothEnergy = 0;
  let sleeping = false, duration = 0;
  const now = () => performance.now() / 1000;
  const exhaust = document.createElement('i');
  exhaust.className = 'exhaust';
  ship.append(exhaust);
  let frame;
  let visible = true;
  let timer;

  function render(ms) {
    const t = ms / 1000;
    if (t - last >= .031 || reduced.matches) {
      last = t;
      const entry = t - flight;
      const arriving = entry < 2.95 && !reduced.matches;
      const catchup = ease(entry, .34, 1.75);
      const coast = ease(entry, 1.5, 1.26);
      const time = reduced.matches ? 0 : t;
      const elapsed = t - reaction;
      const active = elapsed < duration;

      const isSleeping = sleeping || charState === 'SLEEPING';
      const isListening = charState === 'LISTENING';
      const isThinking = charState === 'THINKING';
      const isSpeaking = charState === 'SPEAKING';
      const isHappy = charState === 'HAPPY' || (active && ['happy', 'wave'].includes(state));
      const isSurprised = charState === 'SURPRISED';
      const isInteracting = charState === 'INTERACTING';

      smoothEnergy += (voiceEnergy - smoothEnergy) * 0.25;
      if (aura) {
        const auraScale = isSpeaking
          ? 1.0 + smoothEnergy * 0.24
          : isListening
            ? 1.0 + Math.max(0.06, smoothEnergy * 0.22) + 0.04 * sin(time * 4.2)
            : isInteracting
              ? 1.06 + 0.03 * sin(time * 3.2)
              : 1.0;
        aura.style.setProperty('--aura-scale', auraScale.toFixed(3));
      }

      const wave = !isSleeping && (isHappy || (active && ['read'].includes(state)))
        ? (active ? ease(elapsed, 0, .24) * (1 - ease(elapsed, duration - .52, .44)) : 0.72 + 0.22 * sin(time * 5.0))
        : 0;

      const paint = ease(t - change, 0, .82);
      const switching = sin(paint * PI);
      const blink = time % 4.6;

      // Subtle autonomous gaze drift when idle and no hand/pointer overrides it.
      let gx = targetX;
      let gy = targetY;
      if (!handGazeActive && targetX === 0 && targetY === 0 && !isSleeping) {
        if (isThinking) {
          gx = -0.24 + 0.06 * sin(time * 1.1);
          gy = -0.14;
        } else if (isListening) {
          gx = 0.0;
          gy = -0.05;
        } else if (isSpeaking) {
          gx = 0.08 * sin(time * 2.1);
          gy = -0.03 + 0.03 * sin(time * 3.4);
        }
      }
      lookX += (gx - lookX) * .12;
      lookY += (gy - lookY) * .12;

      if (arriving) {
        const x = 7 + 24 * sin(catchup * PI) - 7 * coast;
        const y = -33 + 17 * catchup + 16 * coast + 4 * sin(coast * PI);
        const scale = .024 + .88 * catchup + .096 * coast + .23 * sin(coast * PI);
        ship.style.transform = `translate(${x}vw,${y}vh) scale(${scale})`;
        ship.style.opacity = String(ease(entry, .16, .57));
        stage.style.setProperty('--reveal', String(ease(entry, 1.95, .91)));
      } else if (stage.classList.contains('arriving')) {
        ship.style.transform = '';
        ship.style.opacity = '';
        stage.classList.remove('arriving');
        stage.style.removeProperty('--reveal');
      }

      const speakBounce = isSpeaking ? (0.06 + smoothEnergy * 0.16) * Math.abs(sin(time * 9.5)) : 0;
      const surprisePop = isSurprised ? 0.18 * Math.abs(sin(time * 6.0)) : 0;
      const thinkTilt = isThinking ? 0.14 : 0;
      const listenLean = isListening ? 0.04 : 0;

      if (draw && !reduced.matches) {
        exhaust.style.transform = 'translateY(' + (-1.95 * sin(time * 2.15) - 3.2 * switching - 2.3 * wave - 4 * speakBounce) + '%)';
      }

      const pose = {
        time,
        theme: paint > .5 ? style : oldStyle,
        yaw: reduced.matches ? .22 : .22 + lookX + .11 * sin(time * .73) + (arriving ? -.95 * (1 - catchup) + .66 * sin(coast * PI) : 0),
        pitch: isSleeping ? .34 : .04 + lookY + .055 * sin(time * .9) + (arriving ? -.44 * sin(catchup * PI) : 0),
        roll: .054 * sin(time * 1.45) + thinkTilt + .23 * switching + (arriving ? -.49 * sin(catchup * PI * 2) : 0),
        lift: .105 * sin(time * (isSleeping ? 1.1 : 2.15)) + .16 * switching + .12 * wave + speakBounce + surprisePop,
        closed: isSleeping || (blink > 4.44 && !wave && !isSurprised),
        happy: isHappy || wave > .15,
        wave,
        zoom: 1 - .13 * switching + listenLean + (isSpeaking ? smoothEnergy * 0.045 : 0) + (isSurprised ? 0.06 : 0),
      };

      if (draw) draw(pose);
      ship.classList.toggle('talking', (active || isSpeaking) && !arriving);
      ship.classList.toggle('sleeping', isSleeping);

      if (!draw) {
        const sprite = pose.closed
          ? 39
          : pose.happy
            ? 32 + Math.floor(time * 8) % 7
            : (Math.round(pose.yaw * 16 / PI) + 32) % 32;
        const button = canvas.parentElement;
        const position = (sprite % 8) * 100 / 7 + '% ' + Math.floor(sprite / 8) * 25 + '%';
        if (button.style.backgroundPosition !== position) button.style.backgroundPosition = position;

        const dynamicState = isListening || isThinking || isSpeaking || isHappy || isSurprised || isInteracting || handGazeActive;
        if (!arriving && paint === 1 && !active && !dynamicState) {
          button.style.transform = '';
          button.classList.toggle('floating', !isSleeping && !lite);
          if (lite && pose.closed && !isSleeping && !reduced.matches) {
            button.animate([{ transform: 'translateY(0)' }, { transform: 'translateY(-4px)' }, { transform: 'translateY(0)' }],
              { duration: 920, easing: 'ease-in-out' });
          }
          if (!isSleeping && !reduced.matches) timer = setTimeout(restart, blink > 4.44 ? 170 : (4.46 - blink) * 1000);
          return;
        }
        button.classList.remove('floating');
        if (lite) for (const animation of button.getAnimations()) animation.cancel();
        button.style.transform = 'translateY(' + (-19 * pose.lift) + '%) rotate(' + (-pose.roll) + 'rad) scale(' + pose.zoom.toFixed(3) + ')';
      }
    }
    if (reduced.matches) {
      if (t - reaction < duration) timer = setTimeout(restart, (duration - t + reaction) * 1000 + 1);
    } else {
      frame = requestAnimationFrame(render);
    }
  }

  function restart() {
    clearTimeout(timer);
    cancelAnimationFrame(frame);
    if (visible && !document.hidden) { last = -100; frame = requestAnimationFrame(render); }
  }
  function skip() {
    flight = -100;
    if (stage.classList.contains('arriving')) {
      ship.style.transform = ship.style.opacity = '';
      stage.classList.remove('arriving');
      stage.style.removeProperty('--reveal');
    }
    restart();
  }
  function replay() {
    if (reduced.matches) return;
    flight = now();
    stage.dataset.launch = String(flight);
    stage.dispatchEvent(new Event('launch'));
    stage.classList.add('arriving');
    stage.style.setProperty('--reveal', '0');
    ship.style.opacity = '0';
    restart();
  }

  stage.addEventListener('pointermove', e => {
    if (reduced.matches || handGazeActive) return;
    targetX = (e.clientX / innerWidth - .5) * .55;
    targetY = (e.clientY / innerHeight - .5) * .32;
  }, { passive: true });
  stage.addEventListener('pointerleave', () => { if (!handGazeActive) { targetX = targetY = 0; } });
  reduced.addEventListener('change', skip);
  document.addEventListener('visibilitychange', restart);
  restart();

  return {
    replay,
    skip,
    paint(i, animate) {
      oldStyle = style;
      style = i;
      ship.dataset.theme = String(i);
      change = animate && !reduced.matches ? now() : -100;
      restart();
    },
    room(id) {
      stage.dataset.room = id;
      visible = id === 'now';
      ship.hidden = !visible;
      ship.classList.remove('talking');
      reaction = -100;
      restart();
    },
    privacy(value) {
      sleeping = value;
      reaction = -100;
      ship.classList.toggle('sleeping', value);
      if (value) skip();
      restart();
    },
    setLiveState(nextState, energy = 0) {
      const norm = String(nextState || 'IDLE').toUpperCase();
      const changed = norm !== charState;
      charState = norm;
      voiceEnergy = Math.max(0, Math.min(1, Number(energy) || 0));
      ship.dataset.charState = norm;
      if (changed || voiceEnergy > 0.02) restart();
    },
    setEnergy(energy) {
      voiceEnergy = Math.max(0, Math.min(1, Number(energy) || 0));
      if (visible && (charState === 'SPEAKING' || charState === 'LISTENING')) restart();
    },
    setGaze(nx, ny, active) {
      handGazeActive = Boolean(active);
      if (handGazeActive) {
        targetX = (Math.max(0, Math.min(1, nx)) - 0.5) * 0.72;
        targetY = (0.5 - Math.max(0, Math.min(1, ny))) * 0.42;
      } else {
        targetX = 0;
        targetY = 0;
      }
      if (visible) restart();
    },
    react(pose, line, ms) {
      message.textContent = line;
      reaction = now();
      duration = ms / 1000;
      state = pose;
      restart();
    },
  };
}
