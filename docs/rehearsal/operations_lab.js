(() => {
  'use strict'
  const $ = id => document.getElementById(id)
  const stories = [...runtimeStories,...seedStories,...recoveryStories,...engineStories]
  const colors = {
    Success:'#13815c', ManuallySucceeded:'#108765', Error:'#8e2037', Failure:'#d33932',
    Paused:'#e8b72b', Overdue:'#e98529', Running:'#2266c2', Interrupted:'#8750b2',
    Ready:'#70b8eb', WaitTime:'#70b8eb', WaitDependency:'#70b8eb',
  }
  const badge = state => '<span class="state" style="--color:'+(colors[state]||'#b9c7c2')+'">'+
    (statusText[state]||state)+'</span>'
  const categories = [...new Set(stories.map(s=>s.category))]
  const total = stories.reduce((n,s)=>n+s.steps.length,0)
  $('count').textContent = stories.length+' 案 · '+total+' 步'
  let index=0, step=0, timer, chosen, picture, before, records
  function readRoute() {
    const [i,n]=location.hash.slice(1).split('/').map(Number)
    index=stories[i-1]?i-1:0
    step=stories[index].steps[n-1]?n-1:0
    showLibrary()
    showFrame(true)
  }
  function showLibrary() {
    const query=$('search').value.toLowerCase().trim()
    const elements=[]
    for (const group of categories) {
      const hits=stories.filter(s=>s.category===group && JSON.stringify(s).toLowerCase().includes(query))
      if(!hits.length) continue
      const head=document.createElement('h3')
      head.textContent=group+'　'+hits.length
      elements.push(head)
      for(const story of hits) {
        const i=stories.indexOf(story)
        const b=document.createElement('button')
        b.innerHTML='<span>'+String(i+1).padStart(2,'0')+'</span>'+story.title
        b.setAttribute('aria-current',String(i===index))
        b.onclick=()=>changeScene(i)
        elements.push(b)
      }
    }
    $('list').replaceChildren(...elements)
    if(!elements.length) $('list').textContent='未找到匹配的演练。'
  }
  function changeScene(i) {
    stopPlayback()
    index=i; step=0
    $('shelf').classList.remove('open')
    showLibrary()
    showFrame(true)
  }
  function jumpTo(n, autoplay=false) {
    if (!autoplay) stopPlayback()
    step=Math.min(Math.max(0,n),stories[index].steps.length-1)
    if(step===stories[index].steps.length-1) stopPlayback()
    showFrame(false)
  }
  function stopPlayback(){
    clearInterval(timer); timer=null
    $('play').textContent='▶ 播放'
  }
  function togglePlayback(){
    if(timer) return stopPlayback()
    if(step===stories[index].steps.length-1) jumpTo(0)
    timer=setInterval(()=>jumpTo(step+1,true),4500)
    $('play').textContent='Ⅱ 暂停'
  }
  function showChoices(scene){
    const box=$('compare')
    box.replaceChildren()
    if(!scene.engine || !/^11-(02|10|12|13|20)/.test(scene.title))return
    const options=[['02','不干预'],['10','截止前补数'],['20','截止后补数'],['12','改走备用源'],['13','允许重试']]
    const label=document.createElement('small')
    label.textContent='对照场景'
    box.append(label)
    for(const [day,name] of options){
      const button=document.createElement('button')
      button.textContent=name
      const target=stories.findIndex(s=>s.engine && s.title.startsWith('11-'+day))
      button.disabled=target===index
      button.onclick=()=>changeScene(target)
      box.append(button)
    }
  }
  function showFrame(scroll) {
    const scene=stories[index], frames=scene.steps
    const [at,actor,heading,copy,,focus,,,rev]=frames[step]
    chosen=focus
    picture={}; records={}
    for(let i=0;i<=step;i++){
      before={...picture}
      Object.assign(picture,frames[i][4]); Object.assign(records,frames[i][7])
    }
    const hash='#'+(index+1)+'/'+(step+1)
    if(location.hash!==hash) history.replaceState(null,'',hash)
    $('title').textContent=scene.title
    $('goal').textContent=scene.goal
    $('kind').textContent=scene.engine?'引擎回放':'操作剧本'
    $('kind').classList.toggle('engine',!!scene.engine)
    $('part').textContent=(scene.engine?'2026 年 11 月':scene.category)+'　/　'+scene.nodes.length+' 个任务'
    showChoices(scene)
    $('revision').textContent=rev?'SQLite · 修订 '+rev+'　/　本机时区':'描边表示当前选中，橙条表示本步变化'
    $('seedHint').hidden=!scene.edges.some(e=>e[2]==='seed')
    $('previousStory').disabled=index===0
    $('nextStory').disabled=index===stories.length-1
    $('prev').disabled=step===0
    $('next').disabled=step===frames.length-1
    $('position').textContent=(step+1)+' / '+frames.length
    $('explain').innerHTML='<div class="who"><time>'+at+'</time><em>'+actor+
      '</em></div><div><h2>'+heading+'</h2><p>'+copy+'</p></div>'
    $('track').replaceChildren(...frames.map(([time,,label],n)=>{
      const b=document.createElement('button')
      b.className=n===step?'now':n<step?'past':''
      b.title=(n+1)+' · '+time+'　'+label
      b.setAttribute('aria-label',b.title); b.setAttribute('aria-current',String(step===n))
      b.onclick=()=>jumpTo(n)
      return b
    }))
    drawGraph()
    if(scroll) $('list').querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest'})
    const node=$('graph').querySelector('[aria-pressed=true]')
    if (node) node.scrollIntoView({inline:'nearest',block:'nearest'})
  }
  function inspectTask(id){
    chosen=id
    const {nodes,steps,engine}=stories[index]
    const task=nodes.find(t=>t[0]===id)
    const state=picture[id]||'未登记'
    const old=before[id]||'未登记'
    const items=['<b>'+task[1]+'</b>',task[2]+' · '+task[3],
      (old!==state?badge(old)+' → ':'')+badge(state),state==='未登记'?'':state]
    const entry=records[id]
    if(entry) {
      items.push('执行 #'+entry[1]+' · ID '+entry[2],entry[4]?'已派发':'未派发')
      if(entry[3]!=null) items.push('退出码 '+entry[3])
      if(entry[5] && entry[5]!==state) items.push('原始结果 '+entry[5])
    }
    const actual=steps[step][6].filter(l=>l.split('>')[1]===id)
      .map(l=>nodes.find(n=>n[0]===l.split('>')[0])[1])
    items.push(actual.length?'来自 '+actual.join('、'):engine?rules[id]:'本步无已用上游')
    $('inspector').innerHTML=items.filter(Boolean).map(x=>'<span>'+x+'</span>').join('')
    for(const node of $('graph').querySelectorAll('.node')) node.setAttribute('aria-pressed',String(node.dataset.node===id))
  }
  function drawGraph(){
    const scene=stories[index], {nodes,edges,steps}=scene
    const graph=$('graph')
    const cols=1+Math.max(...nodes.map(n=>n[4])), rows=1+Math.max(...nodes.map(n=>n[5]))
    const w=Math.min(217,Math.max(149,Math.floor(($('viewport').clientWidth-40-(cols-1)*47)/cols)))
    const h=78
    const dx=Math.min(w+115,Math.max(w+47,($('viewport').clientWidth-44-w)/Math.max(1,cols-1)))
    const dy=Math.min(h+72,Math.max(h+32,($('viewport').clientHeight-40-h)/Math.max(1,rows-1)))
    const gw=(cols-1)*dx+w, gh=(rows-1)*dy+h
    graph.style.minWidth=(gw+34)+'px'
    graph.style.minHeight=(gh+34)+'px'
    const sx=(graph.clientWidth-gw)/2, sy=(graph.clientHeight-gh)/2
    const places=Object.fromEntries(nodes.map(([id,,,,x,y])=>[id,[sx+x*dx,sy+y*dy]]))
    const active=steps[step][6]
    const palette={used:'#14775c',other:'#91a69e',seed:'#d77e20'}
    const defs=Object.entries(palette).map(([k,v])=>'<marker id="'+k+
      '" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">'+
      '<path d="M0,0 L8,4 L0,8 Z" fill="'+v+'"/></marker>').join('')
    const port=(edge,side,coord)=>{
      const peers=edges.filter(e=>e[side]===edge[side])
        .sort((a,b)=>places[a[1-side]][coord]-places[b[1-side]][coord])
      return (peers.indexOf(edge)-(peers.length-1)/2)*Math.min(13,58/peers.length)
    }
    const lines=edges.filter(([a,b,type])=>type!=='seed'||active.includes(a+'>'+b)).map((edge,i)=>{
      const [a,b,type]=edge, used=active.includes(a+'>'+b)
      const [x,y]=places[a], [tx,ty]=places[b]
      const color=used?type==='seed'?'seed':'used':'other'
      let path
      if(tx===x) {
        const sg=ty>y?1:-1, yy=y+(sg>0?h:0), ey=ty+(sg>0?-5:h+5)
        path='M'+(x+w/2)+' '+yy+' L'+(x+w/2)+' '+ey
      }else{
        const dir=tx>x?1:-1
        const ax=x+(dir===1?w:0), ay=y+h/2+port(edge,0,1)
        const bx=tx+(dir===1?-5:w+5), by=ty+h/2+port(edge,1,1)
        const bend=Math.min((dx-w)*.56,Math.abs(bx-ax)*.46)*dir
        if(Math.abs(tx-x)>dx*1.25){
          const lane=(ty>=y?y+h+(dy-h)/2:y-(dy-h)/2)+((i%3)-1)*5
          path=`M${ax} ${ay} C${ax+bend} ${ay} ${ax+bend*.6} ${lane} ${ax+1.4*bend} ${lane}
            H${bx-1.4*bend} C${bx-bend*.55} ${lane} ${bx-bend} ${by} ${bx} ${by}`
        }else path=`M${ax} ${ay} C${ax+bend} ${ay} ${bx-bend} ${by} ${bx} ${by}`
      }
      return {used,html:`<path d="${path}" stroke="white" stroke-width="5"/>
          <path d="${path}" stroke="${palette[color]}" stroke-width="${used?2.35:1.55}" ${used?'':'stroke-dasharray="5 4"'} marker-end="url(#${color})"/>`}
    })
    graph.innerHTML=`<svg aria-hidden="true" width="100%" height="100%" fill="none"><defs>${defs}</defs>`+
      lines.sort((a,b)=>a.used-b.used).map(r=>r.html).join('')+'</svg>'
    for(const [id,label,group,date] of nodes){
      const [x,y]=places[id], state=picture[id]||'未登记', entry=records[id]
      const el=document.createElement('button')
      el.className='node'+(state==='未登记'?' ghost':'')+(step && id in steps[step][4]?' changed':'')
      el.style.cssText=`left:${x}px;top:${y}px;width:${w}px;height:${h}px`
      el.dataset.node=id
      el.title=[label,group,date,state,scene.engine?rules[id]:''].filter(Boolean).join(' · ')
      el.innerHTML=`<div class="nodeTitle"><b>${label}</b><time>${date}</time></div><small>${group}</small>
        <div class="nodeBottom">${badge(state)}<span>${entry?'#'+entry[1]:''}</span></div>`
      el.onclick=()=>{stopPlayback();inspectTask(id)}
      graph.append(el)
    }
    inspectTask(chosen)
  }
  $('search').oninput=showLibrary
  $('prev').onclick=()=>jumpTo(step-1)
  $('next').onclick=()=>jumpTo(step+1)
  $('restart').onclick=()=>jumpTo(0)
  $('play').onclick=togglePlayback
  $('previousStory').onclick=()=>changeScene(index-1)
  $('nextStory').onclick=()=>changeScene(index+1)
  $('menu').onclick=()=>$('shelf').classList.add('open')
  $('closeLib').onclick=()=>$('shelf').classList.remove('open')
  $('guide').onclick=()=>{stopPlayback();$('help').showModal()}
  addEventListener('hashchange',()=>{stopPlayback();readRoute()})
  addEventListener('keydown',event=>{
    if(event.target.tagName==='INPUT'||$('help').open||event.altKey||event.ctrlKey)return
    if(event.key==='ArrowLeft')jumpTo(step-1)
    else if(event.key==='ArrowRight')jumpTo(step+1)
    else if(event.code==='Space' && event.target.tagName!=='BUTTON')togglePlayback()
    else if(event.key==='Escape')$('shelf').classList.remove('open')
    else return
    event.preventDefault()
  })
  readRoute()
  new ResizeObserver(drawGraph).observe($('viewport'))
})()
