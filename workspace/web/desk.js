'use strict';
(() => {
  const modal = document.querySelector('#desk');
  const tabs = { Library:'library', Imports:'download', Connections:'network', Usage:'tools', Team:'user' };
  const labels = { outlook:'Outlook', gmail:'Gmail', googledrive:'Google Drive', github:'GitHub', notion:'Notion', slack:'Slack' };
  const services = {codex:'ChatGPT', claude:'Claude', gemini:'Gemini', grok:'Grok', hermes:'Hermes'};
  const monthNow = () => new Date().toISOString().slice(0,7);
  const when = value => new Date(value).toLocaleDateString(undefined, {month:'short',day:'numeric'});
  const count = n => n == null ? '—' : n.toLocaleString();
  const money = n => n == null ? '—' : (n/100).toLocaleString('en-US',{style:'currency',currency:'USD'});
  const post = (action, fields={}) => api('/api/desk',{body:{action,...fields}});
  const bridge = (action, fields={}) => api('/api/connectors',{body:{action,...fields}});
  let data, tab, main, feedback, seq=0, month=monthNow(), boardName='', scope='All', project='', query='', order='Recent';
  const text = s => el('p','d-muted',s);
  const sub = s => el('h3','d-caption',s);
  const box = (cls,...nodes) => { const n = el('div',cls); n.append(...nodes); return n; };
  const row = (...nodes) => box('d-row',...nodes);
  const stack = (...nodes) => box('d-stack',...nodes);
  const line = (name,detail,...nodes) => box('d-line',stack(el('strong','',name),text(detail)),...nodes);
  const message = (s,error=false) => {
    feedback.className = 'd-feedback' + (error?' bad':'');
    feedback.textContent = s;
    feedback.hidden = !s;
  };
  function btn(name, fn, cls='', glyph='') {
    const b = button('d-button '+cls);
    if (glyph) b.append(icon(glyph));
    b.append(name);
    b.onclick = async () => {
      b.disabled = true;
      message('');
      try { await fn(); } catch(e) { message(e.message,true); }
      finally { b.disabled = false; }
    };
    return b;
  }
  function input(label, value='', type='text') {
    const node = el(type==='textarea'?'textarea':'input','d-field');
    if(type!=='textarea') node.type=type;
    node.placeholder=label;
    node.setAttribute('aria-label',label);
    node.value=value;
    return node;
  }
  function select(label, pairs, value, fn) {
    const n=el('select','d-field');
    n.setAttribute('aria-label',label);
    for(const [key,title] of pairs) n.add(new Option(title,key));
    n.value=value;
    if(fn) n.onchange=()=>fn(n.value);
    return n;
  }
  const projects = () => [...new Set([...data.files.map(f=>f.project),...data.members.map(m=>m.project),...data.boards])].sort();
  const projectField = (initial, label='Project') => {
    const n=input(label,initial);
    n.setAttribute('list','d-projects');
    n.maxLength=60;
    return n;
  };
  const metric = (name,value,detail) => box('d-metric',sub(name),el('b','',value),text(detail));
  const heading = (title,...rest) => row(el('h2','d-title',title),...rest);
  const titled = (name,field) => { const l=el('label','d-stack',name); l.append(field); return l; };

  async function show(key='Library',notice='') {
    closeNav();
    if (ui.panel.open) closePanel();
    const token=++seq;
    tab=key;
    const nav=el('nav','d-nav');
    nav.setAttribute('aria-label','Company Brain');
    nav.append(box('d-brand',icon('mark'),el('span','','Vesper')));
    for(const [t,ic] of Object.entries(tabs)) {
      const b=btn(t,()=>show(t),'d-tab',ic);
      if(t===key) b.setAttribute('aria-current','page');
      nav.append(b);
    }
    main=el('div','d-content');
    feedback=el('div');
    feedback.setAttribute('role','status');
    const tag=sub('Company Brain');
    const close=btn('',()=>modal.close(),'d-close','close');
    close.setAttribute('aria-label','Close library');
    const list=el('datalist');
    list.id='d-projects';
    modal.replaceChildren(nav,box('d-page',box('d-top',tag,close),feedback,main),list);
    message('Loading…');
    if(!modal.open) modal.showModal();
    try {
      const result=await api('/api/desk?month='+encodeURIComponent(month));
      if(token!==seq || !modal.open) return;
      data=result;
      if(data.demo) tag.textContent+='   /   Demo';
      if(S) S.sources=data.files;
      list.append(...projects().map(p=>new Option(p,p)));
      message(notice);
      await ({Library:library,Imports:imports,Connections:connections,Usage:usage,Team:teamView})[key]();
    } catch(e) { if(token===seq) message(e.message,true); }
  }

  function activity(f,range) {
    const start=new Date();
    start.setHours(0,0,0,0);
    if(range!=='Today') start.setDate(start.getDate()-6);
    const events=f.events.filter(e=>new Date(e.stamp)>=start);
    const last=events.sort((a,b)=>b.stamp.localeCompare(a.stamp))[0];
    return {last,uses:events.reduce((sum,e)=>sum+e.n,0),changed:new Date(f.updated)>=start};
  }
  function library() {
    const files=data.files;
    const skills=files.filter(f=>['skill','reference'].includes(f.kind));
    if(!projects().includes(project)) project='';
    const search=input('Search titles, files or projects',query,'search');
    const items=el('div','d-items'), filters=box('d-segments'), metrics=box('d-metrics');
    const draw=()=>{
      const visible=files.filter(f=>!project||project===f.project);
      metrics.replaceChildren(metric('Today',visible.filter(f=>activity(f,'Today').uses).length,'files used'),
        metric('Last 7 days',visible.filter(f=>activity(f,'Week').uses).length,'files used'),
        metric('Skills',visible.filter(f=>skills.includes(f)).length,project?'in project':'in the library'));
      const sets=['All','Today','7 days','Pinned','Skills'];
      filters.replaceChildren(...sets.map(s=>{
        const b=btn(s,()=>{scope=s;draw();},s===scope?'chosen':'');
        b.setAttribute('aria-pressed',String(scope===s));
        return b;
      }));
      const list=[];
      for(const f of visible) {
        const a=activity(f,scope);
        if((scope==='Skills' && !skills.includes(f)) ||
           (scope==='Pinned' && !f.pinned) || (['Today','7 days'].includes(scope) && !(order==='Modified'?a.changed:a.uses)) ||
           ![f.file,f.title,f.project,f.kind].join(' ').toLowerCase().includes(query.trim().toLowerCase())) continue;
        list.push({f,...a,date:order==='Modified'?Date.parse(f.updated):Date.parse(a.last?.stamp||f.updated)});
      }
      list.sort((a,b)=>order==='Most used'?b.uses-a.uses||b.date-a.date:
        order==='Title'?a.f.title.localeCompare(b.f.title):b.date-a.date);
      items.replaceChildren();
      if(!list.length) items.append(text('No files in this view. Choose another period, import a file or clear the filters.'));
      for(const {f,last,uses} of list) {
        const glyph={lane:'plane',skill:'spark',reference:'spark',import:'download',note:'note'}[f.kind]||'file';
        const name=f.kind==='lane'?'Telegram · '+titleCase(topicOf(f))+' · '+labelOf(f):f.title;
        const open=btn('',()=>detail(f),'d-file',glyph);
        const activityLabel=last&&order!=='Modified'?titleCase(last.action)+' '+when(last.stamp)+' · '+uses+(uses===1?' use':' uses'):'Modified '+when(f.updated);
        open.append(stack(el('strong','',name),text(f.kind+'  ·  '+f.file)),el('span','d-project',f.project),
                    el('span','d-activity',activityLabel));
        const pin=btn(f.pinned?'★':'☆',()=>file(f,f.project,!f.pinned),'d-pin'+(f.pinned?' pinned':''));
        pin.setAttribute('aria-label',(f.pinned?'Unpin ':'Pin ')+name);
        items.append(box('d-record',open,pin));
      }
    };
    search.oninput=()=>{query=search.value;draw();};
    const pr=select('Filter by project',[['','All projects'],...projects().map(x=>[x,x])],project,v=>{project=v;draw();});
    const sort=select('Sort by',['Recent','Most used','Modified','Title'].map(x=>[x,x]),order,v=>{order=v;draw();});
    main.replaceChildren(heading('Library',btn('Import',()=>show('Imports'),'accent','plus')),
      metrics,row(search,pr,sort),filters,items,
      text('Uses count opens, attachments and retrievals in Vesper. Choose Modified to filter by changes on disk instead. Periods use your device’s local time.'));
    draw();
  }
  async function file(f,name,pinned) {
    await post('file',{id:f.id,project:name,pinned});
    if(name!==f.project && project) project=name;
    return show('Library');
  }
  async function detail(f) {
    const token=++seq;
    const doc=await api('/api/sources/'+f.id);
    if(token!==seq) return;
    const pr=projectField(f.project);
    const buttons=row(btn(attached().includes(f.id)?'Detach':'Attach to message',()=>{
      if(!attached().includes(f.id)&&attached().length>=MAX_SOURCES) throw Error('Remove an attachment first. Each message can use up to three.');
      if(toggleSource(f.id)) modal.close();
    },'accent','attach'),btn('Share excerpt',()=>publish(f,doc)));
    if(f.kind==='import') buttons.append(btn('Remove import',async()=>{
      if(!confirm('Remove this copy from search and recall? Saved message snapshots and shared excerpts will remain.')) return;
      await post('forget',{id:f.id});
      await refreshState();
      await show('Library','Import removed.');
    }));
    const recent=f.events.filter(e=>Date.now()-Date.parse(e.stamp)<7*86400000);
    const breakdown=['opened','attached','retrieved'].map(k=>k+' '+recent.filter(e=>e.action===k).reduce((n,e)=>n+e.n,0));
    main.replaceChildren(btn('← Library',()=>show('Library'),'back'),heading(f.title),
      text(f.file+'  ·  '+f.kind+'  ·  Modified '+when(f.updated)),
      text('Previous seven days before this open  ·  '+breakdown.join('  ·  ')),
      row(pr,btn('Save project',()=>file(f,pr.value,f.pinned))),buttons,
      text('Attached text can be read by agents used in this room.'),el('pre','d-doc',doc.text));
    main.scrollTop=0;
  }

  function publish(f,doc) {
    const pr=projectField(boardName||f.project,'Team project'), excerpt=input('Excerpt','','textarea');
    excerpt.maxLength=40000;
    const audience=text('');
    const update=()=>{
      const people=data.members.filter(m=>m.project===pr.value.trim()).map(m=>m.login);
      audience.textContent='Visible to '+(people.join(', ')||'you')+' and future members of this project.';
    };
    pr.oninput=update; update();
    main.replaceChildren(btn('← File',()=>detail(f),'back'),heading('Share an excerpt'),text(f.title),
      titled('Team project',pr),audience,text('Copy just the text you want on the team board. The title travels with it.'),
      el('pre','d-doc short',doc.text),excerpt,
      btn('Publish excerpt',async()=>{
        await post('publish',{project:pr.value,body:excerpt.value,title:f.title});
        boardName=pr.value.trim();
        await show('Team','Published a copy. Changes to the source stay private.');
      },'accent'));
  }

  function imports() {
    const upload=input('Choose files','','file');
    upload.multiple=true;
    upload.accept='.eml,.txt,.md,.json,.csv';
    const preview=box('d-stack');
    function review(rows) {
      if(!rows.length) throw Error('No readable records returned.');
      const pr=projectField(project||'Inbox','Import project');
      const entries=rows.map(r=>{
        const check=input('Select '+r.title,'','checkbox');
        const details=el('details','d-details');
        details.append(el('summary','',r.title),el('pre','d-doc short',r.body));
        return {r,check,node:box('d-choice',check,details)};
      });
      const submit=btn('Import selected',async()=>{
        const chosen=entries.filter(e=>e.check.checked).map(e=>e.r);
        if(!chosen.length) throw Error('Select at least one item.');
        const result=await post('import',{project:pr.value,rows:chosen});
        scope='All'; project=pr.value.trim(); query='';
        await refreshState();
        await show('Library',result.added+' added · '+result.skipped+' duplicates skipped.');
      },'accent');
      preview.replaceChildren(sub('Review before importing'),text('Selected text becomes searchable in your private Library. Memory searches can send matching excerpts to the agent you choose.'),
        row(pr,btn('Select all',()=>entries.forEach(e=>e.check.checked=true)),submit),...entries.map(e=>e.node));
      preview.scrollIntoView({block:'nearest'});
    }
    main.replaceChildren(heading('Imports'),sub('From a file'),
      text('Choose Outlook EML, CSV, JSON, Markdown or plain text. Use UTF-8 and keep the batch under 160 KB. Attachments are skipped.'),
      row(upload,btn('Preview files',async()=>{
        const files=[...upload.files];
        if(!files.length || files.reduce((n,f)=>n+f.size,0)>160000 || files.length>100)
          throw Error('Choose 1–100 files totalling up to 160 KB.');
        const rows=[];
        for(const f of files) rows.push(...(await post('preview',{name:f.name,body:await f.text()})).rows);
        review(rows);
      },'accent')),sub('From Composio'));
    if(!data.bridge || !data.connections.checked) {
      main.append(line('Outlook, Gmail and Drive',data.bridge?'Check your accounts before previewing.':'Requires a host with the Codex MCP bridge enabled.',
        btn('Connections',()=>show('Connections'))));
    } else {
      for(const [key,detail] of [['outlook','Latest 5 inbox messages'],['gmail','Latest 10 inbox summaries'],['googledrive','15 recently modified file names and links']]) {
        const accounts=data.connections.accounts[key]||[];
        if(!accounts.length) {
          main.append(line(labels[key],detail,btn('Connect',async()=>{
            message('Requesting a sign-in link…');
            const {url}=await bridge('connect',{service:key});
            const a=el('a','d-link','Sign in to '+labels[key]+' via Composio ↗');
            a.target='_blank'; a.href=url; a.rel='noreferrer noopener';
            message('');
            preview.replaceChildren(a,text('After sign-in, check connections again.'),btn('Connections',()=>show('Connections')));
          })));
          continue;
        }
        const pick=select(labels[key]+' account',[['','Choose account'],...accounts.map(v=>[v,v])],'');
        main.append(line(labels[key],detail,pick,btn('Preview',async()=>{
          if(!pick.value) throw Error('Choose an account first.');
          message('Reading '+labels[key]+'…');
          preview.replaceChildren();
          const r=await bridge('preview',{service:key,account:pick.value});
          message('');
          review(r.rows);
        })));
      }
    }
    main.append(preview);
  }

  function connections() {
    const info=data.connections;
    const planButton=name=>{
      const record=data.usage.plans.find(v=>v.service.toLowerCase()===name.toLowerCase());
      return btn(record?.plan||'Track plan',()=>editPlan(record?.service||name,record));
    };
    main.replaceChildren(heading('Connections',btn('Import',()=>show('Imports'))),
      sub('Workspace tools'),text('Available for single-turn lookups. App views read saved snapshots.'),
      box('d-tags',...[...Object.values(data.builtins),...Object.values(S?.apps||{})].map(t=>el('span','',t))));
    for(const a of (S?.agents||[]).filter(a=>a.id!=='note'))
      main.append(line(a.name,a.detail,el('span',a.available?'d-good':'d-muted',a.available?'Ready':'Unavailable')));
    if(data.configured.length) main.append(sub('Configured in this repository'),text(data.configured.join(' · ')));
    main.append(sub('Host MCP servers'));
    if(!data.bridge) {
      main.append(text(data.demo?'The demo does not start MCP servers.':'To check tools and connected accounts, set VESPER_CODEX_MCP=1 on a trusted host with Codex and restart Vesper.'),
        text('Checks start your configured MCP servers. Only the owner can request imports.'));
    } else {
      main.append(row(btn('Check connections',async()=>{
        message('Checking MCP servers and Composio accounts…');
        await bridge('inventory');
        if(tab==='Connections' && modal.open) await show('Connections');
      },'accent'),text(info.checked?'Last checked '+new Date(info.checked).toLocaleString():'No check yet.')),
        text('Starts configured servers and lists tool names. Only the fixed import actions can read connected apps.'));
      if(info.checked) {
        const search=input('Filter servers or tools','','search'), list=box('d-stack');
        const draw=()=>{
          list.replaceChildren();
          const q=search.value.toLowerCase();
          for(const s of info.servers) {
            const tools=s.tools.filter(t=>s.name.toLowerCase().includes(q)||t.toLowerCase().includes(q));
            if(!tools.length && !s.name.toLowerCase().includes(q)) continue;
            const details=el('details','d-details');
            details.append(el('summary','',s.name+'   ·   '+(s.tools.length?s.tools.length+' tools reported':'No tools reported')+'   ·   '+s.auth),
              box('d-tags',...tools.map(t=>el('span','',t))));
            if(/^[\w][\w .-]{0,59}$/.test(s.name)) details.append(planButton(s.name));
            list.append(details);
          }
          if(!list.children.length) list.append(text('No matches.'));
        };
        search.oninput=draw;draw();
        main.append(search,list,sub('Composio accounts'));
        if(info.error) main.append(text(info.error));
        for(const [k,group] of Object.entries(info.accounts))
          main.append(line(labels[k],group.length?group.join('  /  '):'No active connection',planButton(labels[k]),
            ...(['outlook','gmail','googledrive'].includes(k)?[btn(group.length?'Import':'Connect',()=>show('Imports'))]:[])));
      }
    }
    main.append(line('API plans & spend','Track separate billing records for each service.',btn('Usage',()=>show('Usage'))));
  }

  const fields=['service','month','plan','fee','spend','tokens','budget','allowance'];
  function editPlan(name='',p={}) {
    const inputs=Object.fromEntries(fields.map(k=>[k,input(k,k==='service'?name:k==='month'?month:
      p[k]==null?'':(['fee','spend','budget'].includes(k)?(p[k]/100).toFixed(2):p[k]))]));
    inputs.month.readOnly=true;
    if(name) inputs.service.readOnly=true;
    const names=['Service','Month (UTC)','Plan or subscription','Recurring fee · USD','Metered charges · USD',
      'Provider token total','Monthly budget · USD','Monthly token budget'];
    const save=btn('Save record',async()=>{
      const record=Object.fromEntries(fields.map(k=>[k,inputs[k].value.trim()]));
      await post('billing',{rows:[record]});
      await show('Usage','Monthly record saved.');
    },'accent');
    const actions=row(save);
    if(p.month===month) actions.append(btn('Remove record',async()=>{
      if(!confirm('Remove this month’s record? Earlier recurring values may carry forward.')) return;
      await post('clear',{month,service:name});
      await show('Usage');
    }));
    main.replaceChildren(btn('← Usage',()=>show('Usage'),'back'),heading(name||'Add a service'),
      text('Use the monthly total from your provider to include calls outside Vesper. It replaces the local count for this service. Leave unknown figures blank.'),
      box('d-grid',...fields.map((k,i)=>titled(names[i],inputs[k]))),actions,
      text('Fees, plans and budgets carry forward. Enter zero for a cancelled fee. Alerts are advisory and do not change your account.'));
    main.scrollTop=0;
  }
  function usage() {
    const u=data.usage;
    const monthPick=input('Billing month',month,'month');
    monthPick.onchange=()=>{if(monthPick.value){month=monthPick.value;show('Usage');}};
    const rows=[], cards=[];
    const names=new Set([...Object.values(services),...u.plans.map(p=>p.service)]);
    for(const name of names) {
      const p=u.plans.find(v=>v.service===name)||{};
      const c=u.calls.find(v=>services[v.agent]===name)||{};
      const spend=p.fee==null && p.spend==null?null:(p.fee||0)+(p.spend||0);
      const tokens=p.tokens??c.total??null;
      const reporting=c.calls?c.reported+' of '+c.calls+' calls metered · '+count(c.incoming)+' in / '+count(c.outgoing)+' out'+
        (c.cached==null?'':' · '+count(c.cached)+' cached'):'No local calls';
      const title=name+(p.plan?'  ·  '+p.plan:'');
      const summary=stack(line(title,reporting,btn('Edit',()=>editPlan(name,p))),
        text(money(p.fee)+' recurring  +  '+money(p.spend)+' metered  ·  '+count(tokens)+' tokens'+
        (p.tokens!=null?' (provider total)':tokens!=null?' (local)':'')+(p.month&&p.month!==month?' · plan carried forward':'')));
      for(const [unit,used,limit,fmt] of [['USD',spend,p.budget,money],['tokens',tokens,p.allowance,count]]) {
        if(limit==null) continue;
        const caption=fmt(used)+' / '+fmt(limit)+' '+unit;
        if(used==null) summary.append(text(caption+' · usage unknown'));
        else {
          const bar=el('progress'); bar.max=limit||1; bar.value=used;
          const warn=used>=limit?'Limit reached':used>=limit*.8?'Above 80%':'';
          bar.setAttribute('aria-label',name+' '+unit);
          summary.append(row(bar,el('span',warn?'d-warn':'d-muted',caption+' '+warn)));
        }
      }
      cards.push(box('d-bill',summary));
      rows.push({spend,tokens,budget:p.budget});
    }
    const sum=k=>rows.some(r=>r[k]!=null)?rows.reduce((n,r)=>n+(r[k]||0),0):null;
    main.replaceChildren(heading('Usage',monthPick,btn('Add service',()=>editPlan(),'accent','plus')),
      box('d-metrics',metric('Known spend',money(sum('spend')),'fees + charges'),metric('Tokens',count(sum('tokens')),'reported totals'),
        metric('Budgets',money(sum('budget')),'limits set')),
      text('UTC month. A dash means unknown. Local counts cover successful Vesper calls, including planning. Bills and external usage require entry or import. Budgets only warn.'),
      ...cards);
    const upload=input('Billing JSON','','file');
    upload.accept='.json';
    main.append(sub('Monthly statements'),text('Import a JSON array with one full record per service and month. Use USD and the field names below.'),
      el('code','d-code',fields.join(', ')),row(upload,btn('Review statement',async()=>{
        const f=upload.files[0];
        if(!f||f.size>180000) throw Error('Choose a JSON statement up to 180 KB.');
        const rows=JSON.parse(await f.text());
        if(!Array.isArray(rows)||!rows.length||!rows.every(r=>r?.service&&r?.month&&Object.keys(r).every(k=>fields.includes(k))))
          throw Error('Check the statement format and column names.');
        if(!confirm('Replace these '+rows.length+' monthly records?\n'+rows.slice(0,8).map(r=>r.service+' · '+r.month).join('\n'))) return;
        await post('billing',{rows});
        month=rows[0].month;
        await show('Usage','Statement imported.');
      })));
  }

  async function teamView() {
    const token=seq;
    const options=projects();
    boardName=boardName||project||data.boards[0]||options[0]||'Company';
    const pr=projectField(boardName,'Board project');
    const change=btn('Open board',async()=>{
      await post('board',{project:pr.value});
      boardName=pr.value.trim();
      await show('Team');
    });
    const people=data.members.filter(m=>m.project===boardName);
    pr.oninput=()=>{
      const changed=pr.value.trim()!==boardName;
      for(const b of main.querySelectorAll('button')) if(b!==change) b.disabled=changed;
      message(changed?'Open the selected board before changing access or posting.':'');
    };
    main.replaceChildren(heading('Team'),row(pr,change),text('Members see this project’s board, including earlier posts. Rooms, agents and Library files stay private. Publish excerpts from a file in Library.'),
      sub(boardName+'  /  Members'));
    if(data.sharing||data.demo) {
      if(data.demo) main.append(text('Demo memberships are local only. No one can sign in.'));
      else main.append(text('Give teammates this address after granting access. No email is sent.'),el('code','d-code',location.origin+'/team'));
      const email=input('Tailscale email','','email');
      const role=select('Role',[['reader','Reader'],['contributor','Contributor']],'reader');
      const save=async(login,type)=>{
        await post('member',{project:boardName,login,role:type});
        await show('Team',type==='remove'?'Access revoked.':'Membership saved.');
      };
      for(const m of people) main.append(line(m.login,m.role,btn('Change role',()=>{
        email.value=m.login;role.value=m.role;role.focus();
      }),btn('Revoke',()=>save(m.login,'remove'))));
      main.append(row(email,role,btn('Grant access',()=>{
        if(!confirm('Grant '+role.value+' access to all current and future posts in '+boardName+' for '+email.value+'?')) return;
        return save(email.value.trim(),role.value);
      })),text('Readers can view posts. Contributors can add notes under their own email.'));
    } else main.append(text('Only you. Enable VESPER_TEAM=1 behind private Tailscale Serve to grant access.'));
    const note=input('Write a project note','','textarea');
    note.maxLength=4000;
    main.append(sub(boardName+'  /  Shared board'),note,row(btn('Post note',async()=>{
      await post('note',{project:boardName,body:note.value});
      await show('Team');
    },'accent'),btn('Refresh',()=>show('Team'))));
    const result=await post('board',{project:boardName});
    if(seq!==token) return;
    if(!result.items.length) main.append(text('Nothing has been shared here yet.'));
    for(const item of result.items) {
      main.append(line(item.title||'Note',item.author+' · '+when(item.created),btn('Remove',async()=>{
        if(!confirm('Remove this post from the board?')) return;
        await post('remove',{project:boardName,id:item.id});
        await show('Team');
      })),el('pre','d-doc short',item.body));
    }
  }

  actions.desk=()=>show();
  actions.connections=()=>show('Connections');
  modal.addEventListener('close',()=>{seq++;modal.replaceChildren();data=null;});
  document.addEventListener('keydown',e=>{
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='j') {
      e.preventDefault(); show();
    }
    if(modal.open&&(e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k') modal.close();
  },true);
})();
