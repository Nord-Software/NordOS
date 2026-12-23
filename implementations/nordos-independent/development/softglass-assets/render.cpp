// SPDX-License-Identifier: BSD-3-Clause
// Offline EGL renderer for the VM. Output is straight RGBA, top scanline first.
#include "../../../../desktop/NordCompositor/src/session/live_landscape.h"
#include <EGL/egl.h>
#include <GLES3/gl3.h>
#include <iostream>
#include <fstream>
#include <vector>
#include <cstdio>
#include <cassert>
#include <string>
#include <cmath>
GLuint compile(GLenum type,const char *src){
    auto s=glCreateShader(type); glShaderSource(s,1,&src,nullptr); glCompileShader(s);int ok;
    glGetShaderiv(s,GL_COMPILE_STATUS,&ok); if(!ok){char b[8000]; glGetShaderInfoLog(s,sizeof b,nullptr,b); std::cerr<<b<<"\n";exit(2);}
    return s;
}
int main(int argc,char**argv) {
    if(argc!=4) return 1;
    int w=atoi(argv[1]), h=atoi(argv[2]);
    EGLDisplay d=eglGetDisplay(EGL_DEFAULT_DISPLAY);
    assert(eglInitialize(d,nullptr,nullptr));
    EGLint n, cfg[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES3_BIT,EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_ALPHA_SIZE,8,EGL_NONE};
    EGLConfig c;assert(eglChooseConfig(d,cfg,&c,1,&n)&&n>0);
    EGLint surfattr[]={EGL_WIDTH,w,EGL_HEIGHT,h,EGL_NONE}; EGLSurface surf=eglCreatePbufferSurface(d,c,surfattr);
    EGLint ctxattr[]={EGL_CONTEXT_CLIENT_VERSION,3,EGL_NONE};
    EGLContext ctx=eglCreateContext(d,c,EGL_NO_CONTEXT,ctxattr); assert(eglMakeCurrent(d,surf,surf,ctx));
    std::cerr<<glGetString(GL_RENDERER)<<"\n";
    std::ifstream f("mountain.frag"); std::string fs((std::istreambuf_iterator<char>(f)),{});
    auto prog=glCreateProgram();
    glAttachShader(prog,compile(GL_VERTEX_SHADER,"#version 300 es\nvoid main(){gl_Position=vec4(gl_VertexID==1?3.:-1.,gl_VertexID==2?3.:-1.,0.,1.);}"));
    glAttachShader(prog,compile(GL_FRAGMENT_SHADER,fs.c_str()));glLinkProgram(prog);GLint ok;glGetProgramiv(prog,GL_LINK_STATUS,&ok);assert(ok);glUseProgram(prog);
    auto u=[&](auto key){return glGetUniformLocation(prog,key);};
    glViewport(0,0,w,h);glUniform2f(u("resolution"),w,h);
    const int layer=atoi(argv[3]);
    glUniform1i(u("layer"),layer);
    if(layer>=0){
        const auto &pane=nord::session::mountain::panes.at(layer);
        glUniform4f(u("windowRect"),pane.left,pane.bottom,pane.right,pane.top);
    }
    if(layer==-2) glUniform1f(u("travel"),1.f);
    glDrawArrays(GL_TRIANGLES,0,3);
    std::vector<unsigned char> pixels(w*h*4);glReadPixels(0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,pixels.data());
    assert(!glGetError());
    for(int row=h-1;row>=0;--row)
        if(fwrite(&pixels[row*w*4],4,w,stdout)!=size_t(w))return 3;
}
