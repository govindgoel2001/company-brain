'use strict';
const projects=document.querySelector('#projects'), items=document.querySelector('section');
const msg=document.querySelector('#status'), form=document.querySelector('form');
const note=form.querySelector('textarea'), refresh=document.querySelector('#refresh');
let seq=0;
async function load(write=false) {
  const token=++seq, project=projects.value;
  form.hidden=true;
  refresh.disabled=projects.disabled=true;
  items.replaceChildren();
  msg.textContent='Loading…';
  try {
    const options=write?{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action:'note',project,body:note.value})}:{};
    const res=await fetch('/api/board'+(project?'?project='+encodeURIComponent(project):''),{...options,cache:'no-store'});
    if(token!==seq) return;
    if(!res.ok) {
      if(res.status===403) projects.replaceChildren();
      throw Error('Unable to access this board. Check your membership and refresh.');
    }
    const data=await res.json();
    if(token!==seq) return;
    if(write) note.value='';
    projects.replaceChildren(...data.projects.map(p=>new Option(p,p)));
    projects.value=data.project;
    form.hidden=data.role!=='contributor';
    msg.textContent=data.role+'  ·  '+data.items.length+' recent posts  ·  Contributors share their email with this project.';
    for(const item of data.items) {
      const article=document.createElement('article');
      for(const [tag,value] of [['small',item.author+'  ·  '+new Date(item.created).toLocaleString()],
        ['h2',item.title],['p',item.body]]) {
        if(!value) continue;
        const n=document.createElement(tag);
        n.textContent=value;
        article.append(n);
      }
      items.append(article);
    }
  } catch(e) { msg.textContent=e.message; }
  finally { if(token===seq) refresh.disabled=projects.disabled=false; }
}
refresh.onclick=()=>load();
projects.onchange=()=>{note.value='';load();};
form.onsubmit=e=>{e.preventDefault();load(true);};
window.addEventListener('pageshow',()=>load());
