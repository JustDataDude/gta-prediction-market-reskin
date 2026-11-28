/* Original procedural soundtrack. No remote audio, playback only on a user gesture. */
(function(root){
  class ViceRadio {
    constructor(onState){this.onState=onState;this.ctx=null;this.timer=null;this.playing=false;this.station=0;this.step=0;this.volume=.18;}
    async play(){if(this.playing)return;this.ctx=this.ctx||new (root.AudioContext||root.webkitAudioContext)();if(!this.master){this.master=this.ctx.createGain();this.master.connect(this.ctx.destination);this.analyser=this.ctx.createAnalyser();this.analyser.fftSize=64;this.master.connect(this.analyser);}await this.ctx.resume();this.master.gain.value=this.volume*.3;this.playing=true;this.step=0;this.tick();this.timer=setInterval(()=>this.tick(),180);this.onState(true);}
    pause(){clearInterval(this.timer);this.timer=null;this.playing=false;if(this.ctx)this.ctx.suspend();this.onState(false);}
    setVolume(v){this.volume=Math.max(0,Math.min(1,v));if(this.master)this.master.gain.setTargetAtTime(this.volume*.3,this.ctx.currentTime,.04);}
    tick(){if(!this.playing)return;const ctx=this.ctx;const roots=[[45,41,48,43],[48,43,46,41],[50,45,43,48]][this.station];const base=roots[Math.floor(this.step/16)%4];const play=(note,duration,type,level)=>{const o=ctx.createOscillator(),g=ctx.createGain(),at=ctx.currentTime;o.type=type;o.frequency.value=440*Math.pow(2,(note-69)/12);g.gain.setValueAtTime(.001,at);g.gain.linearRampToValueAtTime(level,at+.025);g.gain.exponentialRampToValueAtTime(.001,at+duration);o.connect(g);g.connect(this.master);o.start();o.stop(at+duration+.02);};
      play(base+[12,19,24,15,19,24,22,19][this.step%8],.28,'triangle',.35);
      if(this.step%4===0)play(base-12,.55,'sine',.8);
      if(this.step%16===0)for(const note of [base,base+3,base+7])play(note,2.7,'sine',.2);
      if(this.step%4===2)play(84,.055,'triangle',.06);
      this.step++;
    }
    levels(){if(!this.playing||!this.analyser)return Array(16).fill(2);const a=new Uint8Array(32);this.analyser.getByteFrequencyData(a);return Array.from(a.slice(0,16),v=>2+v/255*26);}
  }
  root.ViceRadio=ViceRadio;
})(globalThis);
