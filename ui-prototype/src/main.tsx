import { useState, useMemo, useRef, useEffect, useCallback, memo, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Activity, ArrowDown, ArrowLeft, ArrowUpRight, Check, ChevronDown, ChevronRight, CircleHelp, Clock3, Command, Layers3, RotateCcw, Search, Server, ShieldCheck, Star, Terminal, X } from 'lucide-react';
import './style.css';

type Host = { id: string; name: string; group: string; source: string; address: string };
type View = 'connections' | 'restart';
type Phase = 'idle' | 'checking' | 'ready' | 'warning';
const groups = ['Produktion', 'Staging', 'Entwicklung'];
const fixtures: Host[] = Array.from({length: 300}, (_, i) => {
  const num = String(i + 1).padStart(3, '0');
  return {id: num, name: ['web','api','worker','cache','monitor','gateway'][i % 6] + '-' + num, group: groups[Math.floor(i / 6) % 3], source: i % 4 === 3 ? 'WinSCP' : i % 4 === 2 ? 'Eigene' : 'SSH Config', address: 'host-' + num + '.example.invalid'};
});
const matches = (h: Host, q: string) => [h.name,h.group,h.source,h.address].some(v=>v.toLowerCase().includes(q.trim().toLowerCase()));
const rowHeight = 48;
const PhaseBadge = ({phase}:{phase:Phase}) => <span className={'phase '+phase}><i/>{({idle:'Ausstehend',checking:'Wird geprüft',ready:'Bereit',warning:'Hinweis'})[phase]}</span>;

const RestartRow = memo(function RestartRow({host,picked,phase,toggle,index,offset}:{host:Host;picked:boolean;phase:Phase;toggle:(id:string)=>void;index:number;offset:number}) {
  return <div className="restart-row matrix" role="row" aria-rowindex={index+2} data-testid="restart-row" style={{transform:'translateY('+offset+'px)'}}>
    <span role="cell"><input type="checkbox" aria-label={host.name+' auswählen'} checked={picked} onChange={()=>toggle(host.id)}/></span>
    <span role="cell" className="host-label"><Server size={15}/><strong>{host.name}</strong></span>
    <span role="cell" className="env-label">{host.group}</span>
    <span role="cell"><PhaseBadge phase={phase}/></span>
  </div>;
});

function RestartList({rows,selected,phases,toggle,toggleAll,resetKey}:{rows:Host[];resetKey:string;selected:Set<string>;phases:Record<string,Phase>;toggle:(id:string)=>void;toggleAll:()=>void}) {
  const scroll = useRef<HTMLDivElement>(null);
  const all = useRef<HTMLInputElement>(null);
  const count = rows.reduce((acc,h)=>acc+Number(selected.has(h.id)),0);
  const getItemKey=useCallback((i:number)=>rows[i].id,[rows]);
  const v=useVirtualizer({count:rows.length,getScrollElement:()=>scroll.current,estimateSize:()=>rowHeight,getItemKey,overscan:4});
  useEffect(()=>{ if(all.current) all.current.indeterminate=count>0 && count<rows.length; },[count,rows.length]);
  useEffect(()=>{ if(scroll.current) scroll.current.scrollTop=0; },[resetKey]);
  return <div role="table" aria-label="Serverliste für Massen-Neustart" aria-rowcount={rows.length+1} className="restart-table">
    <div role="row" aria-rowindex={1} className="matrix matrix-head">
      <span role="columnheader"><input ref={all} type="checkbox" aria-label="Alle sichtbaren Treffer auswählen" checked={rows.length>0&&count===rows.length} disabled={rows.length===0} onChange={toggleAll}/></span>
      <span role="columnheader">Server <ArrowDown size={12}/></span><span role="columnheader">Umgebung</span><span role="columnheader">Vorprüfung</span>
    </div>
    <div className="scrollport" data-testid="restart-scroll" ref={scroll} role="rowgroup">
      {rows.length ? <div className="virtual-space" style={{height:v.getTotalSize()}}>
        {v.getVirtualItems().map(item=>{const h=rows[item.index];return <RestartRow key={item.key} host={h} picked={selected.has(h.id)} phase={phases[h.id]??'idle'} toggle={toggle} index={item.index} offset={item.start}/>;})}
      </div> : <div className="empty"><Search size={22}/>Keine passenden Server</div>}
    </div>
  </div>;
}

function App(){
  const [view,setView] = useState<View>('connections');
  const [group,setGroup]=useState('Alle Verbindungen');
  const [query,setQuery]=useState('');
  const [pick,setPick]=useState(fixtures[0]);
  const [fav,setFav]=useState(new Set(['001','003']));
  const [recent,setRecent]=useState(['002','001']);
  const [notes,setNotes]=useState<Record<string,string>>({'001':'Demo-Verbindung für die erste UI-Abnahme.'});
  const [size,setSize]=useState(30);
  const [only,setOnly]=useState(false);
  const [selected,setSelected]=useState(new Set(fixtures.slice(0,30).map(h=>h.id)));
  const [phases,setPhases]=useState<Record<string,Phase>>({});
  const [running,setRunning]=useState(false);
  const timer=useRef<number|null>(null);
  const [toast,setToast]=useState('');
  const search=useRef<HTMLInputElement>(null);
  const palette=useRef<HTMLDialogElement>(null);
  const go=useCallback((next:View)=>{setView(next);setQuery('');},[]);
  const show=useCallback((g:string)=>{go('connections');setGroup(g);},[go]);
  useEffect(()=>{const fn=(e:KeyboardEvent)=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='p'){e.preventDefault();if(!palette.current?.open)palette.current?.showModal();}if(e.key==='/'&&!e.ctrlKey&&!e.metaKey&&!(e.target instanceof HTMLInputElement||e.target instanceof HTMLTextAreaElement)&&!palette.current?.open){e.preventDefault();search.current?.focus();}};window.addEventListener('keydown',fn);return()=>window.removeEventListener('keydown',fn);},[]);
  useEffect(()=>()=>{if(timer.current!==null)window.clearInterval(timer.current);},[]);
  useEffect(()=>{if(!toast)return;const t=window.setTimeout(()=>setToast(''),3600);return()=>window.clearTimeout(t);},[toast]);
  const showRestart=useMemo(()=>fixtures.slice(0,size).filter(h=>matches(h,query)&&(!only||selected.has(h.id))),[size,query,only,selected]);
  // Selection updates must not reset scroll when the filter does not depend on selection.
  const unfiltered=useMemo(()=>fixtures.slice(0,size).filter(h=>matches(h,query)),[size,query]);
  const restartRows=only?showRestart:unfiltered;
  const rows=useMemo(()=>fixtures.slice(0,30).filter(h=>matches(h,query)&&(group==='Alle Verbindungen'||(group==='Favoriten'?fav.has(h.id):group==='Zuletzt verwendet'?recent.includes(h.id):h.group===group))),[group,query,fav,recent]);
  const flip=useCallback((id:string)=>setSelected(prev=>{const n=new Set(prev);if(n.has(id))n.delete(id);else n.add(id);return n;}),[]);
  const toggleAll=()=>setSelected(prev=>{const n=new Set(prev);const every=restartRows.every(h=>n.has(h.id));restartRows.forEach(h=>every?n.delete(h.id):n.add(h.id));return n;});
  const targetIds=fixtures.slice(0,size).filter(h=>selected.has(h.id)).map(h=>h.id);
  const checks=targetIds.filter(id=>phases[id]==='ready'||phases[id]==='warning').length;
  const checksWarning=targetIds.filter(id=>phases[id]==='warning').length;
  function simulate(){
    if(!targetIds.length||running)return;
    const ids=targetIds.slice();setRunning(true);setPhases(Object.fromEntries(ids.map(id=>[id,'checking'])));
    let cursor=0;
    timer.current=window.setInterval(()=>{
      const batch=ids.slice(cursor,cursor+6);
      setPhases(prev=>{const next={...prev};for(const id of batch)next[id]=Number(id)%11===0?'warning':'ready';return next;});
      cursor+=batch.length;
      if(cursor>=ids.length){window.clearInterval(timer.current!);timer.current=null;setRunning(false);setToast('Demo-Vorprüfung abgeschlossen.');}
    },85);
  }
  function changeSize(n:number){
    if(timer.current!==null)window.clearInterval(timer.current);
    timer.current=null;setRunning(false);setSize(n);setSelected(new Set(fixtures.slice(0,n).map(h=>h.id)));setPhases({});setOnly(false);
  }
  function nav(label:string,icon:ReactNode,active:boolean,action:()=>void){return <button className={'nav '+(active?'active':'')} aria-current={active?'page':undefined} onClick={action}>{icon}<span>{label}</span>{active&&<ChevronRight className="nav-chevron" size={14}/>}</button>;}
  return <div className="shell">
    <header className="top"><div className="brand"><div className="logo"><Terminal size={20}/></div><div>SSH Manager<small>WORKSPACE</small></div></div><button className="top-command" onClick={()=>palette.current?.showModal()}><Command size={15}/> Befehlspalette <kbd>Strg P</kbd></button><span className="demo"><i/> DEMO · OFFLINE</span></header>
    <aside className="sidebar" aria-label="Navigation">
      <div className="nav-group"><span className="eyebrow">WORKSPACE</span>
      {nav('Alle Verbindungen',<Layers3 size={17}/>,view==='connections'&&group==='Alle Verbindungen',()=>show('Alle Verbindungen'))}
      {nav('Favoriten',<Star size={17}/>,view==='connections'&&group==='Favoriten',()=>show('Favoriten'))}
      {nav('Zuletzt verwendet',<Clock3 size={17}/>,view==='connections'&&group==='Zuletzt verwendet',()=>show('Zuletzt verwendet'))}</div>
      <div className="nav-group"><span className="eyebrow">UMGEBUNGEN</span>{groups.map((g,i)=><div key={g}>{nav(g,<i className={'group-dot group-'+i}/>,view==='connections'&&group===g,()=>show(g))}</div>)}</div>
      <div className="nav-group"><span className="eyebrow">WERKZEUGE</span>{nav('Massen-Neustart',<RotateCcw size={17}/>,view==='restart',()=>go('restart'))}</div>
      <div className="sidebar-foot"><ShieldCheck size={18}/><div>Nur Testdaten<small>Kein SSH-Zugriff</small></div></div>
    </aside>
    <main>
      <div className="page-head"><div className="eyebrow brand-text">{view==='restart'?'WERKZEUGE / NEUSTART':'WORKSPACE / VERBINDUNGEN'}</div>
      <h1>{view==='restart'?'Massen-Neustart':group}</h1>
      <p>{view==='restart'?'Server auswählen und die Vorprüfung simulieren. Es wird kein Neustart ausgeführt.':'Verbindungen finden und Details direkt neben der Liste sehen.'}</p></div>
      {view==='restart' ? <>
        <div className="stats">
          <div><Server size={17}/><span>Testserver<strong>{size}</strong></span></div>
          <div><Check size={17}/><span>Ausgewählt<strong>{targetIds.length}</strong></span></div>
          <div><Activity size={17}/><span>Vorprüfung<strong>{checks} / {targetIds.length}{checksWarning>0&&<small> · {checksWarning} Hinweise</small>}</strong></span></div>
        </div>
        <section className="panel restart-panel">
          <div className="panel-tools">
            <label className="search"><Search size={17}/><input ref={search} value={query} onChange={e=>setQuery(e.target.value)} placeholder="Server filtern …" aria-label="Server filtern"/><kbd>/</kbd></label>
            <label className="only"><input type="checkbox" checked={only} onChange={e=>setOnly(e.target.checked)}/> Nur Auswahl</label>
            <label className="size-select"><span className="sr">Testlistengröße</span><select value={size} onChange={e=>changeSize(Number(e.target.value))}><option value={30}>30 Server</option><option value={300}>300 Server</option></select><ChevronDown size={14}/></label>
            <button type="button" className="primary" onClick={simulate} disabled={!targetIds.length||running}><Activity size={16}/>{running?'Läuft …':'Vorprüfung simulieren'}</button>
          </div>
          <RestartList rows={restartRows} selected={selected} phases={phases} toggle={flip} toggleAll={toggleAll} resetKey={JSON.stringify([size,query,only])}/>
          <div className="panel-foot"><span>{restartRows.length} Treffer</span><span><ShieldCheck size={14}/> Simulation, keine Serveraktion</span></div>
        </section>
      </> : <div className="connection-grid">
        <section className="panel connection-list" aria-label="Verbindungen">
          <div className="panel-tools"><label className="search"><Search size={17}/><input ref={search} value={query} onChange={e=>setQuery(e.target.value)} placeholder="Verbindungen suchen …" aria-label="Verbindungen suchen"/><kbd>/</kbd></label><span className="subtle">{rows.length} Treffer</span></div>
          <div className="connections-scroll">{rows.length?rows.map(h=><button key={h.id} className={'connection '+(h.id===pick.id?'chosen':'')} aria-pressed={h.id===pick.id} onClick={()=>setPick(h)}><span className="machine"><Server size={16}/></span><span><strong>{h.name}</strong><small>{h.address}</small></span><span className="connection-group">{h.group}</span>{fav.has(h.id)?<Star className="star" size={16}/>:<ChevronRight size={16}/>}</button>):<div className="empty"><Search size={22}/>Keine passenden Verbindungen</div>}</div>
        </section>
        <section className="panel detail" aria-label="Verbindungsdetails">
          <div className="detail-top"><span className="machine large"><Server size={24}/></span><button aria-label={fav.has(pick.id)?'Aus Favoriten entfernen':'Zu Favoriten hinzufügen'} className={'icon '+(fav.has(pick.id)?'star':'')} onClick={()=>setFav(old=>{const n=new Set(old);if(n.has(pick.id))n.delete(pick.id);else n.add(pick.id);return n;})}><Star size={18}/></button></div>
          <div className="eyebrow">VERBINDUNGSDETAILS</div><h2>{pick.name}</h2><code>{pick.address}</code>
          <dl><dt>Umgebung</dt><dd>{pick.group}</dd><dt>Quelle</dt><dd>{pick.source}</dd><dt>Port</dt><dd>22</dd></dl>
          <label className="notes">Notiz <textarea value={notes[pick.id]??''} placeholder="Notiz für diese Verbindung …" onChange={e=>setNotes(prev=>({...prev,[pick.id]:e.target.value}))}/></label>
          <button type="button" className="primary connect" onClick={()=>{setRecent(prev=>[pick.id,...prev.filter(id=>id!==pick.id)]);setToast('Demo: kein Terminal oder SSH gestartet.');}}><Terminal size={17}/> Verbinden simulieren <ArrowUpRight size={14}/></button>
        </section>
      </div>}
      <footer><span><CircleHelp size={15}/> UI-Prototyp · keine Verbindung zu echten Systemen</span><button className="text-button" onClick={()=>go(view==='restart'?'connections':'restart')}>{view==='restart'?<><ArrowLeft size={14}/> Zu den Verbindungen</>:<>Massen-Neustart ansehen <ChevronRight size={14}/></>}</button></footer>
    </main>
    <dialog ref={palette} aria-label="Befehlspalette" className="palette">
      <div><strong>Befehlspalette</strong><button className="icon" aria-label="Schließen" onClick={()=>palette.current?.close()}><X size={18}/></button></div>
      <button onClick={()=>{show('Alle Verbindungen');palette.current?.close();}}><Layers3 size={16}/> Alle Verbindungen</button>
      <button onClick={()=>{go('restart');palette.current?.close();}}><RotateCcw size={16}/> Massen-Neustart</button>
    </dialog>
    {toast&&<div className="toast" role="status"><Check size={16}/>{toast}</div>}
  </div>;
}
createRoot(document.getElementById('root')!).render(<App/>);
