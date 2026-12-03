import { useState, useMemo, useRef, useEffect, useCallback, memo, type KeyboardEvent } from 'react';
import { createRoot } from 'react-dom/client';
import { useVirtualizer } from '@tanstack/react-virtual';
import { ChevronDown, ChevronRight, ChevronsDownUp, ChevronsUpDown, CircleHelp, Ellipsis, Folder, ListChecks, Plus, RotateCcw, Search, Server, Terminal, X } from 'lucide-react';
import './style.css';

type Host = { id:string; name:string; address:string; source:string; folder:string };
type Environment = ''|'live'|'test';
type Desired = 'aktiv'|'inaktiv';
type Service = {name:string; desired:Desired};
type Config = {environment?:Environment; services:Service[]};
type Phase = 'offen'|'läuft'|'bereit'|'Hinweis';
const sources=['Eigene Verbindungen','SSH Config','WinSCP'];
const folders=['Web & API','Dienste','Monitoring'];
const fixtures:Host[]=Array.from({length:300},(_,i)=>{
 const id=String(i+1).padStart(3,'0');
 return {id,name:['web','api','worker','cache','monitor','gateway'][i%6]+'-'+id,address:'host-'+id+'.example.invalid',source:sources[Math.floor(i/10)%3],folder:folders[Math.floor(i/4)%3]};
});
const catalog=fixtures.slice(0,30);
const serviceNames=['nginx.service','wildfly.service','docker.service','postgresql.service','redis.service','node-exporter.service'];
const noServices:Service[]=[];
const emptyConfig:Config={services:noServices};
const match=(h:Host,q:string)=>[h.name,h.address,h.source,h.folder].some(v=>v.toLowerCase().includes(q.trim().toLowerCase()));
const envLabels:Record<Environment,string>={'':'Unbekannt',live:'Live',test:'Test'};
const textEntry=(target:EventTarget|null)=>target instanceof HTMLInputElement && target.type!=='checkbox'||target instanceof HTMLTextAreaElement||target instanceof HTMLSelectElement||target instanceof HTMLElement&&target.isContentEditable;

function Tick({label,checked,mixed=false,onChange}:{label:string;checked:boolean;mixed?:boolean;onChange:()=>void}){
 const ref=useRef<HTMLInputElement>(null);
 useEffect(()=>{if(ref.current)ref.current.indeterminate=mixed;},[mixed]);
 return <input ref={ref} type="checkbox" aria-label={label} checked={checked} onChange={onChange}/>;
}
function ConnectionTree({query,selected,toggle,onPick,opened,setOpened}:{query:string;selected:Set<string>;toggle:(ids:string[])=>void;onPick:(host:Host)=>void;opened:Set<string>;setOpened:(f:(old:Set<string>)=>Set<string>)=>void}){
 const tree=useRef<HTMLUListElement>(null);
 const [active,setActive]=useState(sources[0]);
 const filtered=catalog.filter(h=>match(h,query));
 const groups=sources.map(s=>({name:s,hosts:filtered.filter(h=>h.source===s),sub:folders.map(f=>({name:f,key:s+'/'+f,hosts:filtered.filter(h=>h.source===s&&h.folder===f)})).filter(f=>f.hosts.length)})).filter(s=>s.hosts.length);
 const searchMode=Boolean(query.trim());
 const expand=(key:string,force?:boolean)=>setOpened(old=>{const n=new Set(old);if(force??!n.has(key))n.add(key);else n.delete(key);return n;});
 const visible=groups.flatMap(s=>[s.name,...(searchMode||opened.has(s.name)?s.sub.flatMap(f=>[f.key,...(searchMode||opened.has(f.key)?f.hosts.map(h=>h.id):[])]):[])]);
 const tabKey=visible.includes(active)?active:visible[0];
 function navigate(e:KeyboardEvent<HTMLLIElement>,key:string,parent?:string,open?:boolean,children?:string[],toggleChecks?:()=>void,pick?:()=>void){
  if(e.target!==e.currentTarget)return;
  const i=visible.indexOf(key);let next:string|undefined;
  switch(e.key){
   case 'ArrowDown':next=visible[i+1];break;case 'ArrowUp':next=visible[i-1];break;case 'Home':next=visible[0];break;case 'End':next=visible.at(-1);break;
   case 'ArrowRight':if(children&&!open)expand(key,true);else next=children?.[0];break;
   case 'ArrowLeft':if(children&&open&&!searchMode)expand(key,false);else next=parent;break;
   case ' ':toggleChecks?.();break;case 'Enter':if(children&&!searchMode)expand(key);else pick?.();break;default:return;
  }
  e.preventDefault();e.stopPropagation();if(next){setActive(next);Array.from(tree.current?.querySelectorAll<HTMLLIElement>('[data-key]')??[]).find(el=>el.dataset.key===next)?.focus();}
 }
 function row(key:string,name:string,hosts:Host[],branch:boolean,open:boolean,host?:Host){
  const count=hosts.reduce((n,h)=>n+Number(selected.has(h.id)),0);
  return <div className={'tree-row'+(count&&count===hosts.length?' checked':'')} onClick={e=>{if((e.target as Element).closest('button,input'))return; e.currentTarget.parentElement?.focus();}} onDoubleClick={()=>host?onPick(host):!searchMode&&expand(key)}>
   {branch?<button className="disclosure" aria-label={name+(open?' zuklappen':' aufklappen')} disabled={searchMode} tabIndex={-1} onClick={()=>expand(key)}>{open?<ChevronDown size={16}/>:<ChevronRight size={16}/>}</button>:<span className="leaf-indent"/>}
   <Tick label={name+' auswählen'} checked={count===hosts.length} mixed={count>0&&count<hosts.length} onChange={()=>toggle(hosts.map(h=>h.id))}/>
   {branch?<Folder size={17} className="folder-icon"/>:<Server size={15} className="host-icon"/>}
   <span className="tree-name">{name}</span>{host?<span className="tree-address">{host.address}</span>:<span className="tree-count">{hosts.length}</span>}
  </div>;
 }
 const props=(key:string,name:string)=>({role:'treeitem',tabIndex:tabKey===key?0:-1,'data-key':key,'aria-label':name,onFocus:(e:React.FocusEvent<HTMLLIElement>)=>{if(e.target===e.currentTarget)setActive(key);}});
 return groups.length?<ul ref={tree} className="tree" role="tree" aria-label="Verbindungsbaum" aria-multiselectable="true">
 {groups.map(s=>{const show=searchMode||opened.has(s.name);return <li {...props(s.name,s.name)} key={s.name} aria-expanded={show} onKeyDown={e=>navigate(e,s.name,undefined,show,s.sub.map(f=>f.key),()=>toggle(s.hosts.map(h=>h.id)))}>
 {row(s.name,s.name,s.hosts,true,show)}
 {show&&<ul role="group">{s.sub.map(f=>{const open=searchMode||opened.has(f.key);return <li {...props(f.key,f.name)} key={f.key} aria-expanded={open} onKeyDown={e=>navigate(e,f.key,s.name,open,f.hosts.map(h=>h.id),()=>toggle(f.hosts.map(h=>h.id)))}>
 {row(f.key,f.name,f.hosts,true,open)}
 {open&&<ul role="group">{f.hosts.map(h=><li {...props(h.id,h.name)} key={h.id} aria-selected={selected.has(h.id)} onKeyDown={e=>navigate(e,h.id,f.key,undefined,undefined,()=>toggle([h.id]),()=>onPick(h))}>{row(h.id,h.name,[h],false,false,h)}</li>)}</ul>}
 </li>;})}</ul>}
 </li>;})}
 </ul>:<div className="empty">Keine passenden Verbindungen.</div>;
}

const RestartRow=memo(function RestartRow({host,config,phase,offset,index,onEnvironment,onServices,onRemove}:{host:Host;config:Config;phase:Phase;offset:number;index:number;onEnvironment:(id:string,value:string)=>void;onServices:(id:string)=>void;onRemove:(id:string)=>void}){
 const first=config.services[0];
 return <div className="matrix restart-row" role="row" aria-rowindex={index+2} data-testid="restart-row" style={{transform:'translateY('+offset+'px)'}}>
  <div role="cell" className="target"><strong>{host.name}</strong><small>{host.address}</small></div>
  <div role="cell"><select aria-label={'Umgebung für '+host.name} value={config.environment??'inherit'} onChange={e=>onEnvironment(host.id,e.target.value)}><option value="inherit">Wie Vorlage</option>{Object.entries(envLabels).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></div>
  <div role="cell" className="service-cell"><button type="button" className="control service-button" aria-label={'Dienste für '+host.name} onClick={()=>onServices(host.id)}><ListChecks size={15}/><span>{first?first.name+' · '+first.desired+(config.services.length>1?' +'+(config.services.length-1):''):'Dienste auswählen'}</span><ChevronDown size={14}/></button></div>
  <div role="cell"><span className={'phase phase-'+phase}>{phase}</span></div>
  <div role="cell"><button type="button" className="icon" aria-label={host.name+' entfernen'} onClick={()=>onRemove(host.id)}><X size={15}/></button></div>
 </div>;
});

function RestartEditor({rows,onBack,loadSample,remove,addFromTree}:{rows:Host[];onBack:()=>void;loadSample:(count:number)=>void;remove:(id:string)=>void;addFromTree:()=>void}){
 const [template,setTemplate]=useState('Neustart-Vorlage');
 const [env,setEnv]=useState<Environment>('');
 const [testRun,setTestRun]=useState(true);
 const [filter,setFilter]=useState('');
 const [config,setConfig]=useState<Record<string,Config>>({});
 const [phases,setPhases]=useState<Record<string,Phase>>({});
 const [running,setRunning]=useState(false);
 const [summary,setSummary]=useState('');
 const [draft,setDraft]=useState<Service[]>([]);
 const [serviceName,setServiceName]=useState('');
 const [editId,setEditId]=useState<string|null>(null);
 const dialog=useRef<HTMLDialogElement>(null);
 const scroll=useRef<HTMLDivElement>(null);
 const timer=useRef<number|null>(null);
 const filtered=useMemo(()=>rows.filter(h=>match(h,filter)),[rows,filter]);
 const itemKey=useCallback((i:number)=>filtered[i].id,[filtered]);
 const v=useVirtualizer({count:filtered.length,getScrollElement:()=>scroll.current,estimateSize:()=>58,getItemKey:itemKey,overscan:5});
 useEffect(()=>{if(scroll.current)scroll.current.scrollTop=0;},[filter]);
 useEffect(()=>()=>{if(timer.current!==null)window.clearInterval(timer.current);},[]);
 const changeEnvironment=useCallback((id:string,value:string)=>setConfig(old=>({...old,[id]:{...(old[id]??emptyConfig),environment:value==='inherit'?undefined:value as Environment}})),[]);
 const chooseServices=useCallback((id:string)=>{setEditId(id);setServiceName('');setDraft(config[id]?.services??[]);dialog.current?.showModal();},[config]);
 function addService(e:React.FormEvent){e.preventDefault();const name=serviceName.trim();if(name&&!draft.some(s=>s.name===name)){setDraft(old=>[...old,{name,desired:'aktiv'}]);setServiceName('');}}
 function apply(){setConfig(old=>Object.fromEntries(Object.entries(old).map(([id,c])=>[id,{...c,environment:undefined}])));setSummary('Alle Server übernehmen die Vorlagenumgebung: '+envLabels[env]+'.');}
 function check(){
  if(!rows.length||running)return;
  const targets=rows.slice();setRunning(true);setSummary('');setPhases(Object.fromEntries(targets.map(h=>[h.id,'läuft'])));
  let index=0, warning=0;
  timer.current=window.setInterval(()=>{
   const entries=targets.slice(index,index+8).map(h=>{
    const found=config[h.id];
    const state:Phase=(found?.environment??env)===''||!found?.services.length?'Hinweis':'bereit';
    if(state==='Hinweis')warning++;
    return [h.id,state] as const;
   });
   index+=entries.length;setPhases(old=>({...old,...Object.fromEntries(entries)}));
   if(index>=targets.length){window.clearInterval(timer.current!);timer.current=null;setRunning(false);setSummary('Demo-Vorprüfung abgeschlossen: '+targets.length+' Server, '+warning+' Hinweise (Umgebung oder Dienste fehlen).');}
  },65);
 }
 const host=rows.find(h=>h.id===editId);
 return <section className="panel editor" aria-label="Neustart-Vorlage">
  <div className="toolbar editor-nav"><button onClick={onBack} className="control">Zurück zum Baum</button><button className="control" disabled={running} onClick={addFromTree}><Plus size={16}/> Server aus Auswahl hinzufügen</button><span className="spacer"/><label className="inline">Testdaten <select aria-label="Testlistengröße" disabled={running} value={rows.length===30?'30':rows.length===300?'300':'custom'} onChange={e=>loadSample(Number(e.target.value))}><option value="custom" disabled>Eigene Auswahl</option><option value="30">30 Server</option><option value="300">300 Server</option></select></label></div>
  <div className="settings"><label>Vorlagenname<input value={template} onChange={e=>setTemplate(e.target.value)}/></label>
   <label>Umgebung der Vorlage<select value={env} disabled={running} onChange={e=>setEnv(e.target.value as Environment)}>{Object.entries(envLabels).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></label>
   <button className="control" disabled={!rows.length||running} onClick={apply}>Für alle Server übernehmen</button>
   <label className="inline test-run"><input type="checkbox" checked={testRun} onChange={e=>setTestRun(e.target.checked)}/> Testlauf</label>
  </div>
  <div className="toolbar restart-toolbar"><label className="search"><Search size={16}/><input aria-label="Server filtern" placeholder="Server filtern …" value={filter} onChange={e=>setFilter(e.target.value)}/></label><span className="muted">{filtered.length} von {rows.length} Servern</span><span className="spacer"/><button className="primary" disabled={!rows.length||running} onClick={check}><ListChecks size={16}/>{running?'Prüfung läuft …':'Vorprüfung simulieren'}</button></div>
  <div className="restart-table" role="table" aria-label="Server für Massen-Neustart" aria-rowcount={filtered.length+1}>
   <div role="row" aria-rowindex={1} className="matrix matrix-head"><span role="columnheader">Server / aktuelles Ziel</span><span role="columnheader">Umgebung</span><span role="columnheader">Dienste / Sollzustand</span><span role="columnheader">Vorprüfung</span><span role="columnheader" aria-label="Aktionen"/></div>
   <div className="scrollport" role="rowgroup" data-testid="restart-scroll" ref={scroll}>
    {filtered.length?<div className="virtual-space" style={{height:v.getTotalSize()}}>{v.getVirtualItems().map(item=>{const h=filtered[item.index];return <RestartRow key={item.key} host={h} config={config[h.id]??emptyConfig} phase={phases[h.id]??'offen'} offset={item.start} index={item.index} onEnvironment={changeEnvironment} onServices={chooseServices} onRemove={remove}/>;})}</div>:<div className="empty">Keine passenden Server. Wähle Verbindungen im Baum oder lade Testdaten.</div>}
   </div>
  </div>
  <div className="statusbar"><span role="status">{summary||'Keine Serveraktion. Nur lokale Simulation.'}</span><span>{testRun?'Testlauf markiert':'Testlauf nicht markiert'}</span></div>
  <dialog ref={dialog} onClose={()=>setEditId(null)} aria-label="Dienste bearbeiten">
   <div className="dialog-head"><div><h2>Dienste bearbeiten</h2><p>{host?.name||''} · Sollzustand je Dienst</p></div><button className="icon" aria-label="Schließen" onClick={()=>dialog.current?.close()}><X size={18}/></button></div>
   <div className="dialog-body">
    <form className="service-form" onSubmit={addService}><label>Dienst <input list="demo-services" value={serviceName} onChange={e=>setServiceName(e.target.value)} placeholder="z. B. nginx.service" required/></label><datalist id="demo-services">{serviceNames.map(s=><option key={s} value={s}/>)}</datalist><button className="control" disabled={!serviceName.trim()||draft.some(s=>s.name===serviceName.trim())}><Plus size={16}/> Hinzufügen</button></form>
    {draft.length?<ul className="draft-list">{draft.map(s=><li key={s.name}><code>{s.name}</code><select aria-label={'Sollzustand für '+s.name} value={s.desired} onChange={e=>{const desired=e.target.value as Desired;setDraft(prev=>prev.map(x=>x.name===s.name?{...x,desired}:x));}}><option value="aktiv">aktiv</option><option value="inaktiv">inaktiv</option></select><button className="icon" aria-label={s.name+' entfernen'} onClick={()=>setDraft(old=>old.filter(x=>x.name!==s.name))}><X size={16}/></button></li>)}</ul>:<p className="empty">Noch keine Dienste ausgewählt.</p>}
   </div>
   <div className="dialog-actions"><button className="control" onClick={()=>dialog.current?.close()}>Abbrechen</button><button className="primary" onClick={()=>{if(editId)setConfig(old=>({...old,[editId]:{...(old[editId]??emptyConfig),services:draft}}));dialog.current?.close();}}>Übernehmen</button></div>
  </dialog>
 </section>;
}

function App(){
 const [view,setView]=useState<'tree'|'restart'>('tree');
 const [search,setSearch]=useState('');
 const [selected,setSelected]=useState(new Set<string>());
 const everyNode=sources.flatMap(s=>[s,...folders.map(f=>s+'/'+f)]);
 const [opened,setOpened]=useState(new Set(everyNode));
 const [targets,setTargets]=useState<string[]>([]);
 const [noti,setNoti]=useState('');
 const searchInput=useRef<HTMLInputElement>(null);
 const action=useRef<HTMLDialogElement>(null);
 const [focusHost,setFocusHost]=useState<Host|null>(null);
 const toggle=useCallback((ids:string[])=>setSelected(old=>{const n=new Set(old);const all=ids.every(id=>n.has(id));ids.forEach(id=>all?n.delete(id):n.add(id));return n;}),[]);
 const remove=useCallback((id:string)=>setTargets(old=>old.filter(x=>x!==id)),[]);
 const rows=useMemo(()=>targets.map(id=>fixtures[Number(id)-1]),[targets]);
 useEffect(()=>{const key=(e:globalThis.KeyboardEvent)=>{if(textEntry(e.target))return;if(e.key==='/'&&view==='tree'&&!action.current?.open){e.preventDefault();searchInput.current?.focus();}if(e.key.toLowerCase()==='p'&&(e.ctrlKey||e.metaKey)&&!action.current?.open){e.preventDefault();setFocusHost(null);action.current?.showModal();}};window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key);},[view]);
 function openRestart(){
  if(selected.size)setTargets(old=>[...new Set([...old,...selected])]);
  else if(!targets.length)setTargets(catalog.map(h=>h.id));
  setView('restart');
 }
 function showHost(h:Host){setFocusHost(h);action.current?.showModal();}
 return <div className="shell">
  <header className="top"><Terminal size={20}/><span className="brand">SSH Manager</span><nav aria-label="Ansicht"><button className={view==='tree'?'current':''} aria-current={view==='tree'?'page':undefined} onClick={()=>setView('tree')}>Verbindungen</button><button className={view==='restart'?'current':''} aria-current={view==='restart'?'page':undefined} onClick={openRestart}>Massen-Neustart</button></nav><span className="spacer"/><span className="offline"><i/> Demo · offline</span></header>
  <main>
   <div className="page-head"><div><h1>{view==='tree'?'Verbindungen':'Massen-Neustart'}</h1><p>{view==='tree'?'Server im Baum suchen, auswählen und gemeinsam bedienen.':'Vorlage und gewünschte Dienste pro Server konfigurieren.'}</p></div><button type="button" className="icon" aria-label="Befehlspalette" onClick={()=>{setFocusHost(null);action.current?.showModal();}}><CircleHelp size={18}/></button></div>
   {view==='tree'&&<section className="panel tree-panel">
    <div className="toolbar"><label className="search tree-search"><Search size={16}/><input ref={searchInput} value={search} onChange={e=>setSearch(e.target.value)} aria-label="Verbindungen suchen" placeholder="Verbindungen suchen …"/></label><button className="primary" disabled={!selected.size} onClick={()=>setNoti(selected.size+' ausgewählt. Demo: Keine SSH-Verbindungen geöffnet.')}><Terminal size={16}/> Verbinden</button><button className="control" onClick={openRestart}><RotateCcw size={16}/> Massen-Neustart {selected.size>0?'('+selected.size+')':''}</button><span className="spacer"/><button className="icon" aria-label="Alle Ordner aufklappen" title="Alle aufklappen" onClick={()=>setOpened(new Set(everyNode))}><ChevronsUpDown size={17}/></button><button className="icon" aria-label="Alle Ordner zuklappen" title="Alle zuklappen" onClick={()=>setOpened(new Set())}><ChevronsDownUp size={17}/></button><details className="more"><summary aria-label="Weitere Aktionen"><Ellipsis size={19}/></summary><button onClick={e=>{setSelected(new Set());e.currentTarget.closest('details')?.removeAttribute('open');}}>Auswahl aufheben</button><button onClick={e=>{e.currentTarget.closest('details')?.removeAttribute('open');setFocusHost(null);action.current?.showModal();}}>Befehlspalette</button></details></div>
    <div className="tree-head"><span>Verbindung</span><span>Adresse / Anzahl</span></div>
    <div className="tree-scroll"><ConnectionTree query={search} selected={selected} toggle={toggle} onPick={showHost} opened={opened} setOpened={setOpened}/></div>
    <div className="statusbar"><span role="status">{noti||catalog.filter(h=>match(h,search)).length+' Verbindungen · '+selected.size+' ausgewählt'}</span><span>Testdaten</span></div>
   </section>}
   <div className="restart-container" hidden={view!=='restart'}>{(rows.length>0||view==='restart')&&<RestartEditor rows={rows} onBack={()=>setView('tree')} loadSample={n=>setTargets(fixtures.slice(0,n).map(h=>h.id))} remove={remove} addFromTree={()=>selected.size?setTargets(old=>[...new Set([...old,...selected])]):setView('tree')}/>}</div>
  </main>
  <dialog ref={action} aria-label={focusHost?'Verbindungsdetails':'Befehlspalette'}><div className="dialog-head"><div><h2>{focusHost?focusHost.name:'Befehlspalette'}</h2><p>{focusHost?focusHost.address:'Schnellfunktionen'}</p></div><button className="icon" aria-label="Schließen" onClick={()=>action.current?.close()}><X size={18}/></button></div><div className="dialog-body dialog-menu">{focusHost?<button className="control" onClick={()=>{toggle([focusHost.id]);action.current?.close();}}>{selected.has(focusHost.id)?'Auswahl entfernen':'Verbindung auswählen'}</button>:<><button className="control" onClick={()=>{setView('tree');action.current?.close();}}>Verbindungen</button><button className="control" onClick={()=>{openRestart();action.current?.close();}}>Massen-Neustart</button></>}</div></dialog>
 </div>;
}
createRoot(document.getElementById('root')!).render(<App/>);
