#version 300 es
precision highp float;
precision highp int;
out vec4 pixel;
uniform vec2 resolution;
uniform float palette, night, travel, seconds;
uniform vec2 sway;
// -1 exports the desktop view, 0..6 are the individual resin layers.
// 7 exports the sky. The extra area comes into view as the camera retreats.
uniform int layer;
uniform vec4 windowRect;

// SoftGlass role colors from NordToolkit 42846d6. Interpolate in RGB like the toolkit.
vec3 rgb(int c){return vec3(c>>16,(c>>8)&255,c&255)/255.;}
vec3 role(int a,int b,int c){
    return mix(mix(rgb(a),rgb(b),min(palette,1.)),rgb(c),max(0.,palette-1.));
}
float sat(float x){return clamp(x,0.,1.);}

float bell(float x){return exp(-x*x);}
float hash(vec2 p){vec3 h=fract(p.xyx*vec3(.1031,.1030,.0973));h+=dot(h,h.yzx+33.33);return fract((h.x+h.y)*h.z);}

// Two summits and the slope of the cut. The flank and upper edge meet in a round corner.
vec3 profile(vec2 p,vec4 bounds,vec3 peak,vec3 saddle){
    vec2 q=(p.xx-vec2(peak.x,saddle.x))/vec2(peak.y,saddle.y);
    vec2 v=vec2(peak.z,saddle.z)*exp(-q*q);
    float slope=-2.*dot(v,q/vec2(peak.y,saddle.y));
    float norm=inversesqrt(1.+slope*slope);
    float side=max(bounds.x-p.x,p.x-bounds.y);
    float d=(p.y-bounds.z-v.x-v.y)*norm;
    vec2 c=vec2(side,d)+bounds.w;
    vec2 pos=max(c,vec2(0.));
    float scale=length(pos);
    vec2 weights=scale>1e-5 ? pos/scale : (side>d?vec2(1.,0.):vec2(0.,1.));
    vec2 normal=vec2(p.x*2.>bounds.x+bounds.y?1.:-1.,0.)*weights.x+vec2(-slope,1.)*norm*weights.y;
    return vec3(scale+min(max(c.x,c.y),0.)-bounds.w,normalize(normal));
}

void main(){
    vec2 uv=(gl_FragCoord.xy-.5*resolution)/min(resolution.y,resolution.x/1.34);
    if (layer>=0) uv=mix(windowRect.xy,windowRect.zw,gl_FragCoord.xy/resolution);
    float time=seconds;
    float glow=travel*sin(time*.32);
    float pull=travel*(.97+.055*cos(.23*time));
    vec2 pan=travel*vec2(.21*sin(.24*time),.035*cos(.21*time))+sway;
    // Camera dollies back, then moves laterally while the scene is idle.
    vec3 air=role(0xA5C4CB,0xA5CAD7,0x9DB5BA);
    vec3 pigment=role(0x5A9178,0x4B96C6,0xBC996E);
    vec3 soft=role(0x91A68A,0xA3B5A4,0xA2AE91);
    vec3 shade=mix(role(0x374A42,0x344C5E,0x514D41),role(0x26312D,0x24323E,0x34332C),night);

    vec3 ember=role(0xA7DC94,0x90EFFD,0xE0A874);
    vec3 lit=mix(ember,role(0xC6FF78,0x88E9FF,0xFFCA88),.72);
    vec3 paper=mix(role(0xF7F1E4,0xF7F1E6,0xF7F0E3),role(0x232A28,0x232B33,0x292C29),night);
    vec3 rim=mix(role(0xF2F3F1,0xF1F3F6,0xF3F1ED),role(0xB3CACC,0xB3CFDA,0xB1C0BF),night);
    vec3 shadow=role(0x171C1B,0x171C22,0x1B1D1B);
    vec3 sky=mix(paper,air,smoothstep(-.10,.53,uv.y+.15*uv.x));
    sky=mix(sky,mix(shade,shadow,smoothstep(-.20,.65,uv.y+.12*uv.x)),night);
    sky+=vec3(1.,.95,.87)*(.055-.045*night)*bell((uv.x+.58-.2*glow)/.55);
    vec2 glint=vec2(-.155+glow*.53,.085+.055*travel*sin(seconds*.15));
    float sun=bell(length((uv-glint)*vec2(2.1,2.5)));
    sky+=.08*sun*mix(paper,lit,night);
    if (layer==7) {
        // Moving skylight on the far plane. Keep the same diffuse Boreal
        // colors at the horizon and carry the light through the zenith.
        float height=smoothstep(.16,.79,uv.y);
        float band=bell((uv.x+.56+.37*uv.y)/.32)+.66*bell((uv.x-.53+.46*uv.y)/.21);
        float dusk=smoothstep(.37,.84,uv.y) * (.54+.25*sin(4.1*uv.x+uv.y*2.6));
        sky=mix(sky,mix(air,shade,.66),dusk);
        sky+=height*band*mix(paper,ember,.45)*.155;
    }
    vec3 rayLight=vec3(0.);
    float through=1.;
    vec2 refraction=vec2(0.);
    float aa=1.1/min(resolution.y,resolution.x/1.34);
    for(int i=0;i<7;i++){
        if(layer>=0 && layer!=i) continue;
        vec4 shape;vec3 a,b,tint;float z,lean,thick,rough;
        if(i==0){
            shape=vec4(-.52,2.72,-.359,.098);
            a=vec3(.79,.43,.245); b=vec3(-.33,.47,.035);
            tint=mix(shade,pigment,.13);z=-.83;lean=-.26;thick=.115;rough=.010;
        }else if(i==1){
            shape=vec4(-.76,.54,-.142,.052);
            a=vec3(-.384,.226,.119); b=vec3(-.028,.48,.04);
            tint=mix(soft,ember,.46);z=-.30;lean=-.104;thick=.115;rough=.0012;
        }else if(i==2){
            shape=vec4(-.37,.677,.032,.045);
            a=vec3(.23,.202,.25); b=vec3(.47,.19,.062);
            tint=pigment;z=.09;lean=.41;thick=.132;rough=.0005;
        }else if(i==3){
            shape=vec4(-.693,.175,-.022,.046);
            a=vec3(-.52,.278,.112); b=vec3(-.282,.097,.051);
            tint=mix(air,pigment,.48);z=.44;lean=.16;thick=.080;rough=.0016;
        }else if(i==4){
            shape=vec4(-.425,.736,.13,.046);
            a=vec3(-.214,.171,.086); b=vec3(.48,.227,.219);
            tint=mix(air,pigment,.10);z=.86;lean=.26;thick=.085;rough=.005;
        }else if(i==5){
            shape=vec4(-2.18,-.75,-.169,.058);
            a=vec3(-1.071,.196,.35);b=vec3(-1.35,.145,.189);
            if(layer==5) {a=vec3(-1.102,.171,.813);b=vec3(-1.39,.238,.527);}
            tint=mix(soft,pigment,.45);z=1.11;lean=-.23;thick=.13;rough=.004;
        }else{
            shape=vec4(.76,2.19,-.128,.055);
            a=vec3(1.155,.195,.29);b=vec3(1.21,.236,.142);
            if(layer==6) {a=vec3(1.037,.16,.66);b=vec3(1.32,.254,.713);}
            tint=mix(air,pigment,.38);z=1.35;lean=.28;thick=.15;rough=.004;
        }
        float dist=2.28+z;
        vec2 plane=uv*(1.+pull/dist)-pan*z/dist+refraction;
        vec2 shift=vec2(lean,.62/dist)-uv/dist+pan/(dist+pull);
        vec3 front=profile(plane,shape,a,b);
        vec3 rear=profile(plane-shift*thick,shape,a,b);
        float d=min(front.x,rear.x);
        float blur=rough+aa*(1.+pull/dist);
        if(d>3.*blur)continue;
        float vis=1.-smoothstep(-blur,blur,d);
        vec2 normal=front.yz;
        float incidence=dot(normal,normalize(vec2(-.62,.85)));
        float shoulder=.042+.055*thick;
        float inner=exp(-max(-front.x,0.)/shoulder);
        float edgeLight=bell((d+.0016)/(.0012+blur));
        float frontLip=bell((front.x+.008)/(.004+blur));
        float backLip=bell((rear.x+.007)/(.003+blur));
        float side=smoothstep(-.018-blur,.006+blur,front.x);
        float edge=inner*(1.-smoothstep(-.016,.002,front.x));

        float body=bell((plane.y-shape.z-.035)/.36);
        vec3 color=mix(tint,shade,.27+.14*(1.-body));
        if(i==0)color=mix(shade,pigment,.18+.18*uv.x);
        if(i==1)color=mix(soft,ember,.47);
        if(i==2)color=pigment*.98;
        if(i>2)color=mix(tint,air,i==4?.22:.06);
        color*=1.+.18*plane.y-.13*plane.x;
        color=mix(color,shadow,night*(i==0?.60:.49));

        vec3 darker=color*color*.90;
        color=mix(color,darker,.38*inner+.21*side+.19*max(-incidence,0.)*inner);
        color+=.064*air*body*bell((plane.x+.14-glow*.4)/.53);
        float trans= i==0?.114:i==1?.26:i==2?.21:i==3?.42:.44;
        // Softbox reflections and the colored return in the rolled lip.
        float rise=sat(.6+.45*incidence);
        float shinebox=bell((plane.x+.31-.16*glow)/.16)+bell((plane.x+.126-.16*glow)/.035);
        float marble=.5+.5*sin(9.*plane.x+15.*plane.y+glow);
        float bevel=bell((front.x+.006)/(.011+blur));
        float shine=.045*inner+.22*edgeLight+.13*backLip+.085*frontLip;
        shine+=bevel*(.08+.52*pow(rise,9.)+.22*shinebox);
        shine*=.08+.82*rise+.44*shinebox;
        float highlight=bell((incidence-.96)/.048)*bell((front.x+.015)/(.037+blur));
        float pathLight=bell((rear.x+.013)/(.002+blur))*(.65+.35*marble);
        float spark=pow(sat(incidence),3.)*edgeLight;

        float sunFactor=bell((plane.x-glint.x)/.24);
        float dapple=.4+.6*bell((plane.y-(shape.z+.037+.094*cos(6.*plane.x+1.4+glow)))/.081);
        vec3 wax=mix(tint,lit,i==1?.84:.17);
        color=mix(vec3(dot(color,vec3(.33333))),color,1.48);
        color*=.82+.23*dapple+.085*sin(8.*plane.x+plane.y*3.+glow);
        color=mix(color,color*color,side*(.62-.44*rise));
        color+=pow(rise,3.)*side*marble*.18*rim;
        color+=.035*bell((plane.x-.535)/.125)*rim;
        color+=.15*sunFactor*(1.-night*.4)*inner*paper;
        color+=.13*lit*edge*sat(incidence);
        color+=.125*pathLight*wax;
        float caustic=bell((front.x+.032)/(.003+blur));
        color+=.13*caustic*marble*wax;
        color+=.25*sun*vec3(1.,.73,.43)*inner*(i>=2?1.:.0);
        if(i==1){
            float key=bell((plane.x+.414-.31*glow)/.37);
            color+=lit*key*(.26*inner+.095*dapple);
            color+=lit*(.16*edge+.32*frontLip)*bell((plane.x+.23-.41*glow)/.19);
            color+=lit*bell((plane.x+.714)/.07)*.21;
        }
        if(i==2) color+=vec3(.03,.13,.11)*bell((plane.x-.28)/.38)*body;
        if(i==0)color=mix(color,color*.44+.24*pigment,1.-smoothstep(-.25,.38,plane.x));
        // A small scattering of suspended air inclusions in the thick resin.
        if((i==1||i==2)&&d<-.038){
            vec2 bubble=plane*15.;
            vec2 cell=floor(bubble);
            vec2 c=fract(bubble)-.25-.5*vec2(hash(cell),hash(cell+23.));
            float r=.012+.043*hash(cell+56.);
            float edgeD=length(c)-r;
            float mask=step(.86,hash(cell+83.))*(1.-smoothstep(-.074,-.046,d));
            float dotAA=aa*13.;
            color+=mask*(.34*bell(length(c-vec2(r*.36,-r*.31))/(.38*r+.34*dotAA))-.15*bell((edgeD+.005)/(.008+dotAA))*(.5+.5*sign(c.y)))*rim;
        }
        color=mix(color,rim,sat((shine+.29*highlight+.32*spark)*(1.-.15*night)));
        color+=.077*edgeLight*air;
        float alpha=vis*sat(1.-trans+.26*inner);
        if(layer==i){pixel=vec4(color*1.07-.043,alpha);return;}
        rayLight+=through*color*alpha;
        through*=1.-alpha;
        refraction+=normal*.076*(edge-.57*side)*vis+shift*.054*vis;
    }
    if(layer>=0 && layer<7){pixel=vec4(0.);return;}
    vec3 outColor=rayLight+sky*through;outColor=outColor*1.07-.043;
    pixel=vec4(outColor+(hash(gl_FragCoord.xy)-.5)/390.,1.);
}
