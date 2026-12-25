const incidents = {
  2:['主行情失败，三个截止依次到来','主源退出码 7，备用源也失败。观察两条告警及估值、发布、报表的最晚启动时刻。'],
  3:['进程异常，只触发失败组告警','进程失去网络挂载，记 Error。区分 FailureGroup 与精确 Failure。'],
  4:['人工取消，普通下游仍会过期','取消既不满足默认依赖，也不匹配失败组。等待中的业务任务仍有各自的截止。'],
  5:['跳过行情后，三个分支结果不同','估值用默认条件，双源估值要求成功组，机器核对只接受 Success。留意放行差异。'],
  6:['容量不足，行情未启动即过期','开放接单时已经晚于主行情的最晚启动。随后观察失败组告警与连锁过期。'],
  9:['命令中断，告警继续等待','中断使进程退出，依赖尚无业务结论。未延期的下游仍会 Overdue。'],
  10:['截止前补数，净值链恢复','托管方在第 2 分钟送来核准价格。人工确认让同一次执行有效成功，保留退出码 7。'],
  11:['废弃错价，保留已派发依据','正常任务已依据先前成功派发。废弃只影响未派发任务，失败组告警也能启动。'],
  12:['备用源救回独立估值','主行情失败。双源估值可用备用源，单源估值、发布和报表依然被阻塞。'],
  13:['自动重试期间，告警没有抢跑','主行情失败后同帧新建等待重试的第 2 次执行。当前执行决定依赖。'],
  16:['强制重跑失败，旧成功不兜底','观察已派发的估值和仍等时间的机器核对。最新结果为 Failure，已用过的依据仍保留。'],
  17:['行情被暂停，截止仍在走','行情本身停在 Paused。暂停不会同时冻结估值链的时间窗口。'],
  18:['正常日，比较两条价格路径','先看顺利完成的一天。估值之后发布净值，再生成报表，未匹配的告警继续等待。'],
  19:['主源迟到，备用源提前放行','备用源先到，双源估值可执行。主源在第 4 分钟成功，错过第 3 分钟的估值截止。'],
  20:['晚一步补数，过期任务不会自愈','与 11 月 10 日比较。人工确认到达时估值已过期，必须另行重跑并核对截止。'],
}
const marketNodes = [
  ['A','主行情','market.UK',0,0],['R','备用行情','market.UK',0,2],
  ['B','估值','fund.UK',1,0],['C','发布净值','fund.UK',2,0],['D','报表','fund.UK',3,0],
  ['E','双源估值','fund.UK',1,2],['F','失败组告警','market.UK',1,1],
  ['G','仅退出失败','market.UK',2,1],['H','仅机器成功','fund.UK',3,1],
]
const rules = {A:'主行情只接受退出码 0',R:'备用源在第 1 分钟开放',B:'默认依赖主行情，最晚第 3 分钟启动',
 C:'默认依赖估值，最晚第 5 分钟启动',D:'默认依赖发布，最晚第 7 分钟启动',
 E:'任一行情满足成功组，最晚第 4 分钟启动',F:'主行情匹配 FailureGroup',
 G:'主行情精确匹配 Failure',H:'仅接受 Success，第 2 至第 6 分钟可启动'}
const names = Object.fromEntries(marketNodes.map(([id,label])=>[id,label]))
const statusText = {Ready:'就绪',WaitTime:'等时间',WaitDependency:'等依赖',Running:'运行中',
 Initialized:'初始化',Success:'成功',Failure:'失败',ManuallySucceeded:'人工成功',Error:'异常',Overdue:'已过期',
 Interrupted:'已中断',Paused:'已暂停',Abolished:'已废弃',Skipped:'已跳过',Cancelled:'已取消'}
const reasons = {
  Failure:'退出码未被接受。新执行已失败，旧执行成功也不能放行尚未派发的下游。',
  Error:'Worker 报告进程错误。失败组可以命中，精确的 Failure 条件保持等待。',
  Interrupted:'命令已停止，业务结果未定。取消与失败条件都没有满足。',
  Cancelled:'主动取消单独归类。依赖该任务的工作按自身截止继续计时。',
  Skipped:'默认依赖接受跳过，明确要求成功的下游还要等待。',
  Overdue:'已超过最晚启动时刻。即使上游随后恢复，这次执行也不会再启动。',
  ManuallySucceeded:'外部已核准行情。人工确认沿用原执行，成功组与精确 Success 的判断不同。',
  Abolished:'撤销最新成功，保留 Worker 退出码和其他任务已有的派发依据。',
  Paused:'本任务等待人工恢复，其他任务不随之暂停。',
}
window.engineStories=Object.entries(incidents).map(([d,[title,goal]])=>{
  const day='11-'+d.padStart(2,'0')
  const nodes=marketNodes.map(([id,label,group,x,y])=>[id,label,group,day,x,y])
  const edges=['AB','AE','RE','AF','AG','AH','BC','CD'].map(edge=>[...edge])
  const steps=window.marketFrames.filter(r=>r[0]===Number(d)).map(([,rev,stamp,delta,links],i)=>{
    const at=new Date(stamp)
    const clock=at.toLocaleTimeString('zh-CN',{hour12:false})+(stamp.includes('.000001')?'⁺':'')
    const stampText=at.toLocaleDateString('sv-SE').slice(5)+' '+clock
    const ids=Object.keys(delta)
    const rerun=d==='16' && delta.A?.[1]===2
    const focus=rerun?'A':ids.find(id=>reasons[delta[id][0]]) || ids.find(id=>delta[id][4]) || ids[0] || 'A'
    const state=delta[focus][0]
    const changes=Object.fromEntries(ids.map(id=>[id,delta[id][0]]))
    const actor=rerun && state==='Ready'?'值班员':['Paused','Abolished','ManuallySucceeded','Skipped','Cancelled','Interrupted'].includes(state)?'值班员':'Scheduler'
    const title=!i?'登记两个任务组，等待开放容量':ids.map(id=>{
      const [s,n,,exit,seq]=delta[id]
      const change=seq && s==='Ready'?'已派发':statusText[s]
      return names[id]+(n>1?' #'+n:'')+' · '+change
    }).join('　')
    const transition=rerun && state==='Ready'
      ? '值班员强制重跑主行情，立即派发第 2 次执行。第 1 次成功只保留在历史和已派发任务的依据里。'
      : d==='20' && state==='ManuallySucceeded'
      ? '值班员在第 4 分钟确认补数成功。单源估值已过期，需要另行重跑。双源估值恰好赶上自己的截止整点，用人工成功作为派发依据。'
      : delta.E?.[4] && links.includes('R>E') && delta.E[0]==='Ready'
      ? '备用源已经满足任一成功条件。双源估值采用这条依据，单源估值仍只看主行情。'
      : delta.A?.[0]==='Failure' && d==='16'
      ? '主行情第 2 次执行返回 7，备用行情返回 8。先前采用主行情的估值仍保留派发依据，尚未启动的机器核对只能看最新结果。'
      : null
    const description=transition || (!i?'两组共 9 个任务。单击任一节点核对它的启动条件和执行 ID。蓝色就绪格尚不一定已派发。':
      (reasons[state] || (state==='WaitTime' && delta[focus][1]>1?'上一执行退出码 7。本次自动重试等到第 1 分钟。':
        rules[focus]+'。'))+(stamp.includes('.000001')?' ⁺ 表示截止整点后的第 1 微秒。':''))
    return [stampText,actor,title,description,changes,focus,links,delta,rev]
  })
  return {category:'引擎回放',engine:true,title:day+'　'+title,goal,nodes,edges,steps}
})
