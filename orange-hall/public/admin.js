import {icon} from './icons.js'
import {campuses,points,pointFor} from './campus.js'

const $=(selector,root=document)=>root.querySelector(selector)
const $$=(selector,root=document)=>[...root.querySelectorAll(selector)]
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const TOKEN_KEY='hall-admin-token'
const INK='#202e45',MUTED='#607087',EDGE='#e4eaf1',ACCENT='#f96721',SOFT='#ffe8d9'
const FONT='12px "Microsoft YaHei","PingFang SC","WenQuanYi Zen Hei",sans-serif'

let entries=[]
let officeItems=[]
let studentItems=[]
let snapshot={overview:{},top:[],hourly:[],recent:[],unanswered:[],visits:{},flows:{flows:[]},system:null}
let resizeTimer=0

const token=()=>sessionStorage.getItem(TOKEN_KEY)||''

async function call(path,options={}){
 const headers={'Accept':'application/json'}
 const value=token()
 if(value)headers['X-Admin-Token']=value
 if(options.body)headers['Content-Type']='application/json'
 const response=await fetch(path,{...options,headers})
 if(response.status===403){askToken('口令不正确，请重新输入。');throw new Error('forbidden')}
 if(!response.ok)throw new Error('HTTP '+response.status)
 return response.json()
}

function askToken(message){
 $('#auth').hidden=false
 $('#auth-note').textContent=message
 setTimeout(()=>$('#auth-input').focus(),40)
}

/* ---------- overview ---------- */

function overview(){
 const data=snapshot.overview||{}
 const total=Number(data.total||0)
 $('#v-total').textContent=Number.isFinite(total)?total:'—'
 $('#v-today').textContent=Number(data.today||0)
 $('#v-distinct').textContent=Number(data.distinct||0)
 $('#v-hit').textContent=total?Math.round(Number(data.hit_rate||0)*100)+'%':'—'
 const v=snapshot.visits||{}
 if($('#v-visits'))$('#v-visits').textContent=Number(v.today||0)
 if($('#v-dwell'))$('#v-dwell').textContent=v.avg_duration?`${v.avg_duration} 秒`:'—'
 renderSystem()
}

function renderSystem(){
 const bar=$('#system-bar')
 const s=snapshot.system
 if(!bar)return
 if(!s){bar.innerHTML='';return}
 const pill=(cls,label)=>`<span class="syspill ${cls}"><i></i>${esc(label)}</span>`
 const items=[
  pill(s.llm?'ok':'warn',`大模型 ${s.llm_model||'未配置'} · ${s.llm?'在线':'离线/降级'}${s.llm_fallback?'（含板端兜底）':''}`),
  pill(s.embed_ready?'ok':s.embed?'warn':'',`向量 RAG · ${s.embed_ready?s.embed:'纯 BM25（未装模型）'}`),
  pill(s.presence?'ok':'',`视觉感知 · ${s.presence?(s.presence_backend||'在线')+'（当前 '+s.presence_count+' 人）':'未连接'}`),
  pill(s.face?'ok':'',`人脸识别 · ${s.face?(s.face_backend||'就绪')+'（已录 '+(s.students||0)+' 人）':'未装模型'}`),
  pill(s.asr?'ok':'',`语音识别 · ${s.asr?(s.asr_engine||'可用')+(s.captions?' + 实时字幕':''):'未加载'}`),
  pill(s.tts?'ok':'',`语音合成 · ${s.tts?'就绪':'未加载'}`),
  pill(s.admin_token?'ok':'warn',`工单口令 · ${s.admin_token?'已保护':'未配置'}`),
  pill('ok',`知识规模 · ${s.places} 服务 / ${s.faq} 指南 / ${s.offices} 办事处`),
 ]
 const t=s.telemetry||{}
 if(t.temp_c!==undefined)items.push(pill(t.temp_c>=75?'warn':'ok',`板端温度 ${t.temp_c}°C`))
 if(t.mem_total_mb)items.push(pill(t.mem_pct>=85?'warn':'ok',`内存 ${(t.mem_used_mb/1024).toFixed(1)} / ${(t.mem_total_mb/1024).toFixed(1)} GB (${t.mem_pct}%)`))
 bar.innerHTML=items.join('')
}

function renderUnanswered(){
 const body=$('#miss-body')
 if(!body)return
 const rows=snapshot.unanswered||[]
 body.innerHTML=rows.length
  ?rows.map(r=>`<tr><td>${esc(r.query)}</td><td><b>${Number(r.count)||0}</b></td><td>${esc(stamp(r.last_ts))}</td><td><button class="small" data-adopt="${esc(r.query)}">一键录入</button></td></tr>`).join('')
  :'<tr><td colspan="4" class="empty">暂无未命中问题，当前知识库覆盖良好。</td></tr>'
}

/* ---------- canvas charts, drawn by hand ---------- */

function canvasBox(canvas){
 const ratio=window.devicePixelRatio||1
 const width=Math.max(1,canvas.clientWidth||320)
 const height=Math.max(1,canvas.clientHeight||200)
 canvas.width=Math.round(width*ratio)
 canvas.height=Math.round(height*ratio)
 const ctx=canvas.getContext('2d')
 ctx.setTransform(ratio,0,0,ratio,0,0)
 ctx.clearRect(0,0,width,height)
 ctx.font=FONT
 ctx.textBaseline='middle'
 return {ctx,width,height}
}

function emptyState(ctx,width,height){
 ctx.fillStyle=MUTED
 ctx.textAlign='center'
 ctx.fillText('暂无提问记录',width/2,height/2)
}

function clip(ctx,text,max){
 let value=String(text)
 if(ctx.measureText(value).width<=max)return value
 while(value.length>1&&ctx.measureText(value+'…').width>max)value=value.slice(0,-1)
 return value+'…'
}

function drawTop(rows){
 const canvas=$('#chart-top')
 if(!canvas)return
 const {ctx,width,height}=canvasBox(canvas)
 if(!rows.length)return emptyState(ctx,width,height)
 const labelWidth=Math.min(168,Math.max(88,width*0.42))
 const valueWidth=32
 const barArea=Math.max(20,width-labelWidth-valueWidth-8)
 const slot=(height-16)/rows.length
 const barHeight=Math.max(6,Math.min(20,slot-6))
 const max=Math.max(...rows.map(row=>Number(row.count)||0),1)
 rows.forEach((row,index)=>{
  const middle=8+slot*index+slot/2
  const top=middle-barHeight/2
  const value=Number(row.count)||0
  ctx.fillStyle=SOFT
  ctx.fillRect(labelWidth,top,barArea,barHeight)
  ctx.fillStyle=ACCENT
  ctx.fillRect(labelWidth,top,Math.max(3,barArea*value/max),barHeight)
  ctx.fillStyle=INK
  ctx.textAlign='right'
  ctx.fillText(clip(ctx,row.query,labelWidth-10),labelWidth-8,middle)
  ctx.textAlign='left'
  ctx.fillStyle=MUTED
  ctx.fillText(String(value),labelWidth+Math.max(3,barArea*value/max)+7,middle)
 })
}

function drawHour(hours){
 const canvas=$('#chart-hour')
 if(!canvas)return
 const {ctx,width,height}=canvasBox(canvas)
 const data=Array.isArray(hours)&&hours.length===24?hours.map(value=>Number(value)||0):new Array(24).fill(0)
 const total=data.reduce((sum,value)=>sum+value,0)
 if(!total)return emptyState(ctx,width,height)
 const left=26,right=8,middle=14,bottom=22
 const plotWidth=Math.max(40,width-left-right)
 const plotHeight=Math.max(40,height-middle-bottom)
 const max=Math.max(...data,1)
 const slot=plotWidth/24
 const barWidth=Math.max(4,slot*0.62)
 ctx.fillStyle=MUTED
 ctx.textAlign='center'
 ctx.strokeStyle=EDGE
 ctx.beginPath()
 ctx.moveTo(left,middle+plotHeight+.5)
 ctx.lineTo(left+plotWidth,middle+plotHeight+.5)
 ctx.stroke()
 data.forEach((value,index)=>{
  const x=left+slot*index+(slot-barWidth)/2
  const barHeight=value?Math.max(3,plotHeight*value/max):0
  ctx.fillStyle=value?ACCENT:'#eef3f9'
  ctx.fillRect(x,middle+plotHeight-barHeight,barWidth,barHeight||1)
  if(index%3===0){
   ctx.fillStyle=MUTED
   ctx.textAlign='center'
   ctx.fillText(index+'时',x+barWidth/2,middle+plotHeight+12)
  }
 })
 ctx.fillStyle=MUTED
 ctx.textAlign='right'
 ctx.fillText(String(max),left-6,middle+4)
}

function drawCharts(){
 drawTop(snapshot.top||[])
 drawHour(snapshot.hourly||[])
}

/* ---------- guided flows ---------- */

/** A count from the server, or 0. NaN must never reach the page. */
function tally(value){
 const number=Number(value)
 return Number.isFinite(number)&&number>0?number:0
}

/** Completion share in whole percent, using the server's own ratio first. */
function percent(flow){
 const enters=tally(flow.enters)
 if(!enters)return 0
 const given=Number(flow.finish_rate)
 if(Number.isFinite(given)&&given>=0)return Math.round(given*100)
 return Math.round(tally(flow.finishes)/enters*100)
}

function flowRows(){
 const rows=snapshot.flows?.flows
 return Array.isArray(rows)?rows.filter(row=>row&&row.flow_id):[]
}

function renderFlows(){
 const box=$('#flow-charts')
 if(!box)return
 const rows=flowRows()
 if(!rows.length){
  box.innerHTML='<p class="empty">暂无流程数据</p>'
  return
 }
 box.innerHTML=rows.map((flow,index)=>{
  const steps=Array.isArray(flow.steps)?flow.steps:[]
  return `<div class="chartbox">
   <h3>${esc(flow.flow_id)}</h3>
   <div class="cards">
    <div class="card" data-k="enter"><span>进入流程</span><b>${tally(flow.enters)}</b></div>
    <div class="card" data-k="finish"><span>完成流程</span><b>${tally(flow.finishes)}</b></div>
    <div class="card" data-k="rate"><span>完成率</span><b>${tally(flow.enters)?percent(flow)+'%':'—'}</b></div>
    <div class="card" data-k="steps"><span>步骤数</span><b>${steps.length}</b></div>
   </div>
   <canvas id="chart-flow-${index}" role="img" aria-label="各步骤到达次数条形图"></canvas>
  </div>`
 }).join('')
 drawFlows()
}

function drawFlows(){
 flowRows().forEach((flow,index)=>drawFlow(document.getElementById('chart-flow-'+index),flow))
}

function drawFlow(canvas,flow){
 if(!canvas)return
 const {ctx,width,height}=canvasBox(canvas)
 const steps=Array.isArray(flow.steps)?flow.steps:[]
 if(!steps.length){
  ctx.fillStyle=MUTED
  ctx.textAlign='center'
  ctx.fillText('暂无流程数据',width/2,height/2)
  return
 }
 const labelWidth=Math.min(112,Math.max(58,width*0.18))
 const valueWidth=34
 const barArea=Math.max(20,width-labelWidth-valueWidth-8)
 const slot=(height-14)/steps.length
 const barHeight=Math.max(6,Math.min(18,slot-6))
 const max=Math.max(...steps.map(row=>tally(row.reached)),1)
 steps.forEach((row,index)=>{
  const middle=7+slot*index+slot/2
  const top=middle-barHeight/2
  const value=tally(row.reached)
  const reach=barArea*value/max
  ctx.fillStyle=SOFT
  ctx.fillRect(labelWidth,top,barArea,barHeight)
  ctx.fillStyle=ACCENT
  ctx.fillRect(labelWidth,top,Math.max(3,reach),barHeight)
  ctx.fillStyle=INK
  ctx.textAlign='right'
  ctx.fillText('第'+(Number(row.n)||index+1)+'步',labelWidth-8,middle)
  ctx.textAlign='left'
  ctx.fillStyle=MUTED
  ctx.fillText(String(value),labelWidth+Math.max(3,reach)+7,middle)
 })
}

/* ---------- recent interactions ---------- */

const typeLabel=value=>value==='place'?'服务':value==='faq'?'事项':'—'

function stamp(value){
 const text=String(value||'')
 return text.length>10?text.slice(5,16).replace('T',' '):text
}

function renderRecent(){
 const rows=snapshot.recent||[]
 const body=$('#recent-body')
 body.innerHTML=rows.length?rows.map(row=>`<tr><td>${esc(stamp(row.ts))}</td><td>${esc(row.query)}</td><td>${esc(typeLabel(row.matched_type))}</td><td>${row.answered?'<span class="ok">已命中</span>':'<span class="no">未命中</span>'}</td></tr>`).join(''):'<tr><td colspan="4" class="empty">还没有提问记录。</td></tr>'
}

/* ---------- knowledge base ---------- */

function field(label,key,value,options={}){
 const tag=options.textarea
  ?`<textarea data-field="${key}" rows="2" maxlength="${options.max||400}">${esc(value||'')}</textarea>`
  :`<input data-field="${key}" value="${esc(value||'')}" maxlength="${options.max||120}"${options.placeholder?` placeholder="${esc(options.placeholder)}"`:''}>`
 return `<label class="mini">${label}${tag}</label>`
}

function rowHtml(item){
 const fields=item.fields||{}
 const place=item.type==='place'
 const detail=place
  ?field('关键词','aliases',(fields.aliases||[]).join('、'),{placeholder:'多个关键词用逗号分隔',max:200})
  :field('答案','answer',fields.answer,{textarea:true})
   +field('所需材料','needs',fields.needs,{max:120})
   +field('关联服务','place',fields.place,{max:12})
   +field('关键词','aliases',(fields.aliases||[]).join('、'),{placeholder:'可选',max:200})
 return `<tr data-id="${esc(item.id)}" data-type="${item.type}" data-overridden="${item.overridden?'true':'false'}">
  <td><span class="chip ${place?'place':'faq'}">${esc(item.id)}</span>${item.overridden?'<span class="change">已修改</span>':''}</td>
  <td>${place?field('名称','name',fields.name,{max:60}):field('标题','title',fields.title,{max:60})}</td>
  <td class="detail">${detail}</td>
  <td><div class="ops"><button class="small primary" data-save>保存</button><button class="small" data-reset${item.overridden?'':' hidden'}>还原</button></div></td>
 </tr>`
}

function renderKb(){
 const term=$('#kb-filter').value.trim().toLowerCase()
 const list=entries.filter(item=>!term
  ||item.id.toLowerCase().includes(term)
  ||JSON.stringify(item.fields||{}).toLowerCase().includes(term))
 const places=list.filter(item=>item.type==='place')
 const faqs=list.filter(item=>item.type==='faq')
 const group=(title,rows)=>`<tr class="group"><td colspan="4">${title} · ${rows.length}</td></tr>`
  +(rows.length?rows.map(rowHtml).join(''):'<tr><td colspan="4" class="empty">没有匹配的条目。</td></tr>')
 $('#kb-body').innerHTML=group('服务',places)+group('事项',faqs)
 const changed=entries.filter(item=>item.overridden).length
 $('#kb-count').textContent=changed+' 条已修改 / 共 '+entries.length+' 条'
}

function readRow(row){
 const type=row.dataset.type
 const payload={}
 $$('[data-field]',row).forEach(element=>{
  const key=element.dataset.field
  if(key==='aliases')payload.aliases=element.value.split(/[,，、\s]+/).filter(Boolean)
  else payload[key]=element.value.trim()
 })
 return {id:row.dataset.id,type,payload}
}

async function saveRow(row){
 const {id,type,payload}=readRow(row)
 if(type==='place'&&!payload.name){flash('服务名称不能为空。');return}
 if(type==='faq'&&!payload.title){flash('事项标题不能为空。');return}
 try{
  await call('/admin/api/kb',{method:'POST',body:JSON.stringify({id,type,payload})})
  flash('已保存，检索索引已重建。')
  await load()
 }catch(error){
  flash(error.message==='forbidden'?'需要口令。':'保存失败，请重试。')
 }
}

async function resetRow(row){
 const id=row.dataset.id
 try{
  await call('/admin/api/kb/'+encodeURIComponent(id),{method:'DELETE'})
  flash('已删除改动，条目回落为原始内容。')
  await load()
 }catch(error){
  flash(error.message==='forbidden'?'需要口令。':'还原失败，请重试。')
 }
}

function flash(message){
 const note=$('#new-note')
 note.textContent=message
 clearTimeout(flash.timer)
 flash.timer=setTimeout(()=>{if(note.textContent===message)note.textContent=''},6000)
}

function nextFaqId(){
 let maximum=0
 entries.forEach(item=>{
  if(item.type!=='faq')return
  const value=Number(String(item.id).replace(/\D/g,''))
  if(Number.isFinite(value)&&value>maximum)maximum=value
 })
 return 'Q'+String(maximum+1).padStart(2,'0')
}

async function addEntry(){
 const kind=$('#new-type').value
 const title=$('#new-title').value.trim()
 const manual=$('#new-id').value.trim()
 const id=kind==='place'?manual.toUpperCase():manual.toUpperCase()||nextFaqId()
 if(kind==='place'&&!id){flash('服务需要填写编号，如 A07。');return}
 if(!title){flash(kind==='place'?'请填写服务名称。':'请填写事项标题。');return}
 const aliases=$('#new-aliases').value.split(/[,，、\s]+/).filter(Boolean)
 const payload=kind==='place'
  ?{name:title,aliases}
  :{title,answer:$('#new-answer').value.trim(),needs:$('#new-needs').value.trim(),
    place:$('#new-place').value.trim().toUpperCase(),aliases}
 try{
  await call('/admin/api/kb',{method:'POST',body:JSON.stringify({id,type:kind,payload})})
  ;['#new-id','#new-title','#new-answer','#new-needs','#new-place','#new-aliases'].forEach(selector=>{$(selector).value=''})
  flash('已添加 '+id+'，检索索引已重建。')
  await load()
 }catch(error){
  flash(error.message==='forbidden'?'需要口令。':'添加失败，请检查编号是否重复。')
 }
}

function syncNewForm(){
 const faq=$('#new-type').value==='faq'
 $$('.faqonly').forEach(node=>{node.hidden=!faq})
 $('#new-id').placeholder=faq?'留空自动编号':'如 A07'
}

/* ---------- building offices management & CSV/JSON batch import ---------- */

function initBuildingSelect(){
 const sel=$('#off-bkey')
 if(!sel)return
 sel.innerHTML=Object.entries(campuses).map(([area,c])=>
  `<optgroup label="${esc(c.name)}校区">${points.filter(p=>p.area===area).map(p=>`<option value="${p.key}">${esc(c.name)} · ${esc(p.name)}</option>`).join('')}</optgroup>`
 ).join('')
}

function flashOffice(message){
 const note=$('#off-note')
 if(!note)return
 note.textContent=message
 clearTimeout(flashOffice.timer)
 flashOffice.timer=setTimeout(()=>{if(note.textContent===message)note.textContent=''},6000)
}

function nextOfficeId(){
 let max=0
 officeItems.forEach(item=>{
  const v=Number(String(item.id||'').replace(/\D/g,''))
  if(Number.isFinite(v)&&v>max)max=v
 })
 return 'OF'+String(max+1).padStart(2,'0')
}

function renderOffices(){
 const body=$('#office-body')
 if(!body)return
 const term=($('#office-filter')?.value||'').trim().toLowerCase()
 const list=officeItems.filter(o=>!term||JSON.stringify(o).toLowerCase().includes(term))
 const changed=officeItems.filter(o=>o.overridden).length
 $('#office-count').textContent=`${changed} 条自定义 / 共 ${officeItems.length} 条`
 body.innerHTML=list.length?list.map(o=>`<tr data-oid="${esc(o.id)}" data-overridden="${o.overridden?'true':'false'}">
  <td><span class="chip office">${esc(o.id)}</span>${o.overridden?'<span class="change">自定义</span>':''}</td>
  <td><b>${esc(o.building)}</b><span class="off-sub">${esc(o.floor_room||'—')}</span></td>
  <td><b>${esc(o.office)}</b><span class="off-sub">${esc(o.duties||'')}</span></td>
  <td>${o.hours?`<div>${esc(o.hours)}</div>`:''}${o.phone?`<div>${esc(o.phone)}</div>`:''}</td>
  <td>${o.overridden?'<button class="small" data-del-office>删除/还原</button>':'<span class="stamp">内置</span>'}</td>
 </tr>`).join(''):'<tr><td colspan="5" class="empty">没有匹配的办事处条目。</td></tr>'
}

async function saveOffice(){
 const bkey=$('#off-bkey').value
 const p=pointFor(bkey)
 const office=$('#off-name').value.trim()
 if(!p||!office){flashOffice('请选择所属楼栋并填写办事处名称。');return}
 const id=$('#off-id').value.trim().toUpperCase()||nextOfficeId()
 const entry={
  id, area:p.area, building_key:p.key, building:p.name,
  floor_room:$('#off-floor').value.trim(),
  office,
  duties:$('#off-duties').value.trim(),
  materials:$('#off-materials').value.trim(),
  hours:$('#off-hours').value.trim(),
  phone:$('#off-phone').value.trim(),
  aliases:$('#off-aliases').value.split(/[,，、;；]+/).map(s=>s.trim()).filter(Boolean),
  source:'admin-import'
 }
 try{
  await call('/admin/api/offices',{method:'POST',body:JSON.stringify(entry)})
  ;['#off-id','#off-floor','#off-name','#off-duties','#off-hours','#off-phone','#off-materials','#off-aliases'].forEach(s=>{$(s).value=''})
  flashOffice(`已保存 ${id}（${p.name} · ${office}），BM25 与向量索引已重建。`)
  await load()
 }catch(err){
  flashOffice(err.message==='forbidden'?'需要口令。':'保存失败，请检查必填字段。')
 }
}

function parseCsv(text){
 const rows=[]
 let row=[],cur='',inQuotes=false
 const s=text.replace(/^\uFEFF/,'').replace(/\r\n/g,'\n')
 for(let i=0;i<s.length;i++){
  const ch=s[i]
  if(inQuotes){
   if(ch==='"'&&s[i+1]==='"'){cur+='"';i++}
   else if(ch==='"')inQuotes=false
   else cur+=ch
  }else if(ch==='"')inQuotes=true
  else if(ch===','){row.push(cur.trim());cur=''}
  else if(ch==='\n'){row.push(cur.trim());if(row.some(Boolean))rows.push(row);row=[];cur=''}
  else cur+=ch
 }
 row.push(cur.trim())
 if(row.some(Boolean))rows.push(row)
 if(rows.length<2)return []
 const headers=rows[0].map(h=>h.trim())
 return rows.slice(1).map(cols=>{
  const obj={}
  headers.forEach((h,i)=>{obj[h]=cols[i]||''})
  if(!obj.id)obj.id=nextOfficeId()
  if(obj.building_key&&!obj.area){const pt=pointFor(obj.building_key);if(pt){obj.area=pt.area;if(!obj.building)obj.building=pt.name}}
  return obj
 })
}

async function importOfficeFile(file){
 if(!file)return
 try{
  const text=await file.text()
  let items=[]
  if(file.name.toLowerCase().endsWith('.json')){
   const parsed=JSON.parse(text)
   items=Array.isArray(parsed)?parsed:(Array.isArray(parsed.offices)?parsed.offices:[parsed])
  }else{
   items=parseCsv(text)
  }
  let seq=Number(nextOfficeId().replace(/\D/g,''))||1
  items=items.map(it=>({...it,id:String(it.id||'').trim()||'OF'+String(seq++).padStart(2,'0')}))
  if(!items.length){flashOffice('文件中未解析出有效办事处记录。');return}
  const res=await call('/admin/api/offices',{method:'POST',body:JSON.stringify({items})})
  flashOffice(`成功导入 ${res.saved} 条办事处，当前共 ${res.total} 条，索引已重建。`)
  await load()
 }catch(err){
  flashOffice(err.message==='forbidden'?'需要口令。':'导入失败：请确认 JSON 或 CSV 格式正确。')
 }
}

function downloadCsvTemplate(){
 const header='id,area,building_key,building,floor_room,office,duties,materials,hours,phone,aliases'
 const sample='OF21,nh,lide,立德楼,4楼402室,示例办事处,负责示例咨询与材料审核,身份证、学生证,工作日 8:30—17:30,027-87650082,示例窗口、402'
 const blob=new Blob(['\uFEFF'+header+'\n'+sample+'\n'],{type:'text/csv;charset=utf-8'})
 const a=document.createElement('a')
 a.href=URL.createObjectURL(blob)
 a.download='whut-offices-template.csv'
 a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}

/* ---------- demo student face database ---------- */

function flashStudent(msg){
 const note=$('#stu-note')
 if(!note)return
 note.textContent=msg
 clearTimeout(flashStudent.timer)
 flashStudent.timer=setTimeout(()=>{if(note.textContent===msg)note.textContent=''},7000)
}

let editingStudentId=null

function setStudentEditMode(stu=null){
 editingStudentId=stu?stu.id:null
 $('#stu-no').value=stu?.student_no||''
 $('#stu-name').value=stu?.name||''
 $('#stu-dorm').value=stu?.dorm||''
 $('#stu-college').value=stu?.college||''
 $('#stu-save-edit').hidden=!stu
 $('#stu-cancel-edit').hidden=!stu
 $('#stu-cam').textContent=stu?'重新采集人脸并覆盖':'香橙派摄像头采集录入'
 if(stu){
  flashStudent(`正在编辑「${stu.name}（${stu.student_no}）」，改完点「保存信息修改」即可保留原人脸特征。`)
  $('#faces').scrollIntoView({behavior:'smooth',block:'start'})
 }
}

function renderStudents(){
 const body=$('#stu-body')
 if(!body)return
 $('#face-count').textContent=`已录入 ${studentItems.length} 名测试学生`
 body.innerHTML=studentItems.length?studentItems.map(s=>`<tr data-sid="${s.id}">
  <td><b>${esc(s.student_no)}</b></td><td>${esc(s.name)}</td><td>${esc(s.dorm||'—')}</td>
  <td>${esc(s.college||'—')}</td><td>${esc(stamp(s.updated_ts))}</td>
  <td class="stu-ops"><button class="small" data-edit-stu>编辑</button><button class="small" data-del-stu>删除</button></td>
 </tr>`).join(''):'<tr><td colspan="6" class="empty">暂未录入测试学生，可用上方按钮采集录入。</td></tr>'
}

function studentDetails(){
 const student_no=$('#stu-no').value.trim()
 const name=$('#stu-name').value.trim()
 const dorm=$('#stu-dorm').value.trim()
 const college=$('#stu-college').value.trim()
 if(!student_no||!name){flashStudent('请先填写测试学号和姓名。');return null}
 return {student_no,name,dorm,college}
}

async function compressPhotoFile(file,maxSide=640,quality=0.82){
 const url=URL.createObjectURL(file)
 try{
  const img=await new Promise((resolve,reject)=>{
   const el=new Image()
   el.onload=()=>resolve(el)
   el.onerror=reject
   el.src=url
  })
  const scale=Math.min(1,maxSide/Math.max(img.naturalWidth||1,img.naturalHeight||1))
  const w=Math.max(1,Math.round((img.naturalWidth||1)*scale))
  const h=Math.max(1,Math.round((img.naturalHeight||1)*scale))
  const canvas=document.createElement('canvas')
  canvas.width=w;canvas.height=h
  canvas.getContext('2d').drawImage(img,0,0,w,h)
  return canvas.toDataURL('image/jpeg',quality)
 }finally{
  URL.revokeObjectURL(url)
 }
}

function b64ToBytes(b64){
 const bin=atob(b64)
 const bytes=new Uint8Array(bin.length)
 for(let i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i)
 return bytes
}

async function saveStudent(details, payload){
 const t0=performance.now()
 const headers={'Accept':'application/json','Content-Type':'application/json'}
 if(token())headers['X-Admin-Token']=token()
 const body=typeof payload==='string'?{...details,image_b64:payload}:{...details,...payload}
 const res=await fetch('/admin/api/students',{
  method:'POST',headers,body:JSON.stringify(body)
 })
 if(res.status===403)throw new Error('forbidden')
 if(!res.ok)throw new Error(await res.text()||'录入失败，请重试。')
 const data=await res.json()
 const ms=Math.round(performance.now()-t0)
 for(const selector of ['#stu-no','#stu-name','#stu-dorm','#stu-college'])$(selector).value=''
 flashStudent(`录入成功：${data.student.name}（${data.student.student_no} · ${ms}ms），仅保存人脸特征。`)
}

function reportEnrollmentError(err){
 if(err.message==='forbidden'){
  askToken('口令不正确，请重新输入。')
 }else{
  flashStudent(err instanceof TypeError?'网络或服务异常，请确认香橙派视觉服务已启动。':err.message)
 }
}

async function enrollStudent(imageB64){
 const details=studentDetails()
 if(!details)return
 flashStudent(`正在上传压缩照片（约 ${Math.round(imageB64.length*0.75/1024)} KB）并提取人脸特征…`)
 try{
  await saveStudent(details,imageB64)
  await load()
 }catch(err){
  reportEnrollmentError(err)
 }
}

let previewInProgress=false

async function previewEnrollment(){
 const details=studentDetails()
 if(!details||previewInProgress)return
 const dialog=$('#stu-preview')
 if(dialog.open)return
 const canvas=$('#stu-preview-image'), placeholder=$('#stu-preview-wait')
 const note=$('#stu-preview-note'), stop=$('#stu-preview-stop')
 const controller=new AbortController()
 const updateNote=(message,ready=false)=>{
  if(note.textContent!==message)note.textContent=message
  note.dataset.ready=String(ready)
 }
 let saving=false, previousFrame=null
 const recentFrames=[]
 const cancel=e=>{if(saving)e.preventDefault()}
 dialog.addEventListener('cancel',cancel)
 dialog.addEventListener('close',()=>controller.abort(),{once:true})
 stop.onclick=()=>dialog.close()
 canvas.hidden=true
 placeholder.hidden=false
 updateNote('请正对镜头。画面清晰后将自动录入。')
 dialog.showModal()
 previewInProgress=true
 try{
  while(dialog.open&&!controller.signal.aborted){
   let frame
   try{
    const qs=previousFrame!==null?`?since=${encodeURIComponent(previousFrame)}`:''
    frame=await call('/admin/api/students/preview'+qs,{cache:'no-store',signal:controller.signal})
    if(!dialog.open||controller.signal.aborted)return
    if(!frame.unchanged&&frame.jpeg&&frame.frame_ts!==previousFrame){
     const bitmap=await createImageBitmap(new Blob([b64ToBytes(frame.jpeg)],{type:'image/jpeg'}))
     try{
      if(!dialog.open||controller.signal.aborted)return
      if(canvas.width!==bitmap.width||canvas.height!==bitmap.height){
       canvas.width=bitmap.width
       canvas.height=bitmap.height
      }
      canvas.getContext('2d').drawImage(bitmap,0,0)
     }finally{bitmap.close()}
     canvas.hidden=false
     placeholder.hidden=true
     // Allow one missed detection, but never count a repeated or stale frame.
     if(previousFrame!==null&&(frame.frame_ts<previousFrame||frame.frame_ts-previousFrame>2)){
      recentFrames.length=0
     }
     previousFrame=frame.frame_ts
     recentFrames.push(frame.ready)
     if(recentFrames.length>3)recentFrames.shift()
     updateNote(frame.ready?'正脸清晰，请保持不动。':frame.hint,frame.ready)
    }
   }catch(err){
    if(!dialog.open||controller.signal.aborted)return
    if(err.message==='forbidden'||err.message==='unauthorized')throw err
    recentFrames.length=0
    previousFrame=null
    canvas.hidden=true
    placeholder.hidden=false
    updateNote('正在重新连接摄像头…')
   }
   if(frame?.ready&&recentFrames.filter(Boolean).length>=2){
    saving=true
    stop.disabled=true
    updateNote('正脸清晰，正在录入…',true)
    const payload=frame.frame_token?{frame_token:frame.frame_token}:{image_b64:frame.jpeg}
    await saveStudent(details,payload)
    dialog.close()
    await load()
    return
   }
   await new Promise(resolve=>setTimeout(resolve,80))
  }
 }catch(err){
  dialog.close()
  reportEnrollmentError(err)
 }finally{
  controller.abort()
  dialog.removeEventListener('cancel',cancel)
  canvas.width=0
  canvas.height=0
  stop.disabled=false
  previewInProgress=false
 }
}

/* ---------- wiring ---------- */

let cases=[],lastTopCaseId=0,newBadgeTimer=0
function renderCases(){
 const openIds=new Set($$('#queue details[open]').map(d=>Number(d.dataset.case)))
 const rows=cases.filter(x=>(!$('#scope').value||x.kind===$('#scope').value)&&(!$('#pending').checked||x.actions.length))
 $('#countCases').textContent=rows.length+' 笔 · '+rows.filter(x=>x.state==='待受理').length+' 笔待受理'
 $('#queue').innerHTML=rows.map(x=>{
  const headInfo=x.kind==='证件申办'
   ?`${x.fields.办理业务||''}${x.fields.姓名?' · '+x.fields.姓名:''}${x.fields.学号?'（'+x.fields.学号+'）':''}`
   :Object.values(x.fields)[0]
  const verified=x.fields.刷脸核验?'　<em class="face-tag">刷脸已核验</em>':''
  return `<details data-case="${x.id}"${openIds.has(x.id)?' open':''}>
 <summary><b>#${x.id}　${x.kind==='窗口预约'?'服务预约':esc(x.kind)}</b>　${esc(headInfo)}${verified}　<span>${x.state}</span></summary>
 <p>${Object.entries(x.fields).map(([k,v])=>esc(k==='办理窗口'?'预约服务':k)+' · '+esc(v)).join('<br>')}</p>
 <ol>${x.history.map(([t,s,n])=>`<li>${t}　${s}　${esc(n)}</li>`).join('')}</ol>
 ${x.actions.length?`<input placeholder="填写处理意见，申请人可见" maxlength="200" aria-label="处理意见">
 ${x.actions.map(state=>`<button class="small" data-state="${state}">${state==='已驳回'?'驳回':(x.state==='待受理'?'受理 · ':'办结 · ')+state}</button>`).join('')}<p role="status"></p>`:''}</details>`
 }).join('')||'暂无工单'
}
async function loadCases(silent=false){
 try{
  const next=(await call('/admin/api/tickets/list',{method:'POST',body:'{}'})).items
  const maxId=next.reduce((m,x)=>Math.max(m,Number(x.id)||0),0)
  const added=lastTopCaseId>0&&maxId>lastTopCaseId?next.filter(x=>x.id>lastTopCaseId).length:0
  const changed=JSON.stringify(next)!==JSON.stringify(cases)
  cases=next
  if(maxId>lastTopCaseId)lastTopCaseId=maxId
  if(!silent||changed)renderCases()
  if(added>0){
   const badge=$('#newCasesBadge')
   if(badge){
    badge.textContent=`新工单 +${added}`
    badge.hidden=false
    clearTimeout(newBadgeTimer)
    newBadgeTimer=setTimeout(()=>{badge.hidden=true},12000)
   }
  }
 }catch{
  if(!silent)$('#queue').textContent='无法加载工单，请检查后台口令配置并刷新。'
 }
}
async function exportCasesCsv(){
 const headers={}
 if(token())headers['X-Admin-Token']=token()
 const res=await fetch('/admin/api/tickets/export',{headers})
 if(res.status===403){askToken('口令不正确，请重新输入。');return}
 if(!res.ok)return
 const blob=await res.blob()
 const day=new Date().toISOString().slice(0,10).replace(/-/g,'')
 const a=document.createElement('a')
 a.href=URL.createObjectURL(blob)
 a.download=`orange-hall-tickets-${day}.csv`
 a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
let npuCtrl=null
async function runNpuMonitor(){
 const box=$('#npu-monitor'),canvas=$('#npu-canvas'),wait=$('#npu-wait'),meta=$('#npu-meta')
 if(!box||!box.open||npuCtrl)return
 npuCtrl=new AbortController()
 const sig=npuCtrl.signal
 let prevTs=null
 try{
  while(box.open&&!sig.aborted){
   if(document.hidden||!$('#auth').hidden||$('#stu-preview')?.open){
    await new Promise(r=>setTimeout(r,300))
    continue
   }
   try{
    const qs='overlay=1'+(prevTs!==null?`&since=${encodeURIComponent(prevTs)}`:'')
    const frame=await call('/admin/api/students/preview?'+qs,{cache:'no-store',signal:sig})
    if(!box.open||sig.aborted)break
    const backend=String(frame.backend||'npu').toUpperCase()
    meta.textContent=`引擎：${backend} · 实时检测人数：${frame.count??0} 人 · 推理耗时：${frame.npu_ms??0} ms`
    if(!frame.unchanged&&frame.jpeg&&frame.frame_ts!==prevTs){
     const bmp=await createImageBitmap(new Blob([b64ToBytes(frame.jpeg)],{type:'image/jpeg'}))
     try{
      if(!box.open||sig.aborted)break
      if(canvas.width!==bmp.width||canvas.height!==bmp.height){
       canvas.width=bmp.width;canvas.height=bmp.height
      }
      canvas.getContext('2d').drawImage(bmp,0,0)
     }finally{bmp.close()}
     canvas.hidden=false
     wait.hidden=true
     prevTs=frame.frame_ts
    }
   }catch(err){
    if(sig.aborted||err.message==='forbidden')break
    meta.textContent='等待香橙派摄像头与 NPU 服务…'
   }
   await new Promise(r=>setTimeout(r,140))
  }
 }finally{
  npuCtrl=null
 }
}
$('#scope').onchange=$('#pending').onchange=renderCases
$('#reloadCases').onclick=()=>loadCases(false)
if($('#exportCases'))$('#exportCases').onclick=exportCasesCsv
if($('#npu-monitor'))$('#npu-monitor').ontoggle=()=>{
 if($('#npu-monitor').open)runNpuMonitor()
 else{npuCtrl?.abort();npuCtrl=null}
}
$('#queue').onclick=async event=>{
 const b=event.target.closest('button[data-state]')
 if(!b)return
 const row=b.closest('details'),id=Number(row.dataset.case)
 const note=$('input',row).value.trim(),msg=$('p[role]',row)
 if(!note){msg.textContent='请填写处理意见';return}
 const previous=cases.find(x=>x.id===id).state,state=b.dataset.state
 if(!confirm('确认将 #'+id+' 更新为「'+state+'」？'))return
 b.disabled=true
 try{
  await call('/admin/api/tickets/update',{method:'POST',body:JSON.stringify({id,previous,state,处理意见:note})})
  await loadCases()
 }catch{msg.textContent='处理失败，请刷新核对工单状态。'}
 finally{b.disabled=false}
}
async function load(){
 $('#updated').textContent='正在更新…'
 try{
  const [stats,board,off,stus]=await Promise.all([
   call('/admin/api/stats'),call('/admin/api/kb'),call('/admin/api/offices'),call('/admin/api/students')
  ])
  await loadCases()
  snapshot=stats
  entries=(board.items||[]).slice()
  officeItems=(off.items||[]).slice()
  studentItems=(stus.items||[]).slice()
  $('#auth').hidden=true
  overview()
  drawCharts()
  renderUnanswered()
  renderFlows()
  renderStudents()
  renderOffices()
  renderRecent()
  renderKb()
  $('#updated').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN',{hour12:false})
 }catch(error){
  $('#updated').textContent=error.message==='forbidden'?'需要访问口令':'数据加载失败'
 }
}

function init(){
 $$('i[data-icon]').forEach(node=>{node.outerHTML=icon(node.dataset.icon)})
 $('#refresh').onclick=()=>load()
 $('#recent-refresh').onclick=()=>load()
 $('#kb-filter').oninput=()=>renderKb()
 $('#new-type').onchange=syncNewForm
 $('#new-save').onclick=addEntry
 initBuildingSelect()
 $('#office-filter').oninput=()=>renderOffices()
 $('#off-save').onclick=saveOffice
 $('#office-template').onclick=downloadCsvTemplate
 $('#office-import').onclick=()=>$('#office-file').click()
 $('#office-file').onchange=e=>{importOfficeFile(e.target.files?.[0]);e.target.value=''}
 $('#office-body').addEventListener('click',async e=>{
  if(!e.target.closest('[data-del-office]'))return
  const row=e.target.closest('tr[data-oid]')
  const id=row?.dataset.oid
  if(!id||!confirm(`确认删除/还原办事处 ${id}？`))return
  try{
   await call('/admin/api/offices/'+encodeURIComponent(id),{method:'DELETE'})
   flashOffice(`已删除/还原 ${id}，索引已重建。`)
   await load()
  }catch(err){flashOffice(err.message==='forbidden'?'需要口令。':'操作失败。')}
 })
 $('#miss-body').addEventListener('click',e=>{
  const btn=e.target.closest('[data-adopt]')
  if(!btn)return
  $('#new-type').value='faq'
  syncNewForm()
  $('#new-title').value=btn.dataset.adopt
  $('#kb').scrollIntoView({behavior:'smooth',block:'start'})
  setTimeout(()=>$('#new-answer').focus(),260)
 })
 $('#stu-cam').onclick=previewEnrollment
 $('#stu-upload').onclick=()=>$('#stu-photo').click()
 $('#stu-cancel-edit').onclick=()=>setStudentEditMode(null)
 $('#stu-save-edit').onclick=async()=>{
  if(!editingStudentId)return
  const details=studentDetails()
  if(!details)return
  try{
   await call('/admin/api/students/'+encodeURIComponent(editingStudentId),{
    method:'POST',body:JSON.stringify(details)
   })
   setStudentEditMode(null)
   flashStudent(`已更新学生信息：${details.name}（${details.student_no}），原人脸特征已保留。`)
   await load()
  }catch(err){
   flashStudent(err.message==='forbidden'?'需要口令。':'保存修改失败，请检查学号是否重复。')
  }
 }
 $('#stu-photo').onchange=async e=>{
  const file=e.target.files?.[0]
  e.target.value=''
  if(!file)return
  try{
   const compressed=await compressPhotoFile(file,640,0.82)
   await enrollStudent(compressed)
  }catch{
   const reader=new FileReader()
   reader.onload=()=>enrollStudent(String(reader.result||''))
   reader.readAsDataURL(file)
  }
 }
 $('#stu-body').addEventListener('click',async e=>{
  const row=e.target.closest('tr[data-sid]')
  if(!row)return
  const sid=Number(row.dataset.sid)
  if(e.target.closest('[data-edit-stu]')){
   const stu=studentItems.find(x=>x.id===sid)
   if(stu)setStudentEditMode(stu)
   return
  }
  if(!e.target.closest('[data-del-stu]'))return
  if(!sid||!confirm('确认删除该测试学生人脸记录？'))return
  try{
   await call('/admin/api/students/'+encodeURIComponent(sid),{method:'DELETE'})
   if(editingStudentId===sid)setStudentEditMode(null)
   flashStudent('已删除测试学生人脸记录。')
   await load()
  }catch(err){flashStudent(err.message==='forbidden'?'需要口令。':'删除失败。')}
 })
 $('#kb-body').addEventListener('click',event=>{
  const button=event.target.closest('button')
  const row=event.target.closest('tr[data-id]')
  if(!button||!row)return
  if(button.dataset.save!==undefined)saveRow(row)
  else if(button.dataset.reset!==undefined)resetRow(row)
 })
 $('#kb-body').addEventListener('keydown',event=>{
  if(event.key!=='Enter'||!event.target.matches('input'))return
  const row=event.target.closest('tr[data-id]')
  if(row){event.preventDefault();saveRow(row)}
 })
 $('#auth-save').onclick=async()=>{
  const username=($('#auth-user')?.value||'admin').trim()
  const password=$('#auth-input').value
  const btn=$('#auth-save')
  btn.disabled=true
  $('#auth-note').textContent='正在验证管理员身份…'
  try{
   const res=await fetch('/admin/api/login',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({username,password})
   })
   if(!res.ok){
    $('#auth-note').textContent=await res.text()||'管理员账号或密码不正确。'
    $('#auth-input').value=''
    $('#auth-input').focus()
    return
   }
   const body=await res.json()
   if(body.token)sessionStorage.setItem(TOKEN_KEY,body.token)
   else sessionStorage.removeItem(TOKEN_KEY)
   $('#auth-input').value=''
   load()
  }catch{
   $('#auth-note').textContent='网络异常，请重试。'
  }finally{
   btn.disabled=false
  }
 }
 if($('#admin-logout'))$('#admin-logout').onclick=()=>{
  sessionStorage.removeItem(TOKEN_KEY)
  location.href='/'
 }
 $('#auth-input').addEventListener('keydown',event=>{
  if(event.key==='Enter')$('#auth-save').click()
 })
 if($('#auth-user'))$('#auth-user').addEventListener('keydown',event=>{
  if(event.key==='Enter')$('#auth-input').focus()
 })
 $$('header nav button').forEach(button=>{
  button.onclick=()=>{
   $$('header nav button').forEach(other=>other.setAttribute('aria-current',other===button?'page':'false'))
   $('#'+button.dataset.jump).scrollIntoView({behavior:'smooth',block:'start'})
  }
 })
 window.addEventListener('resize',()=>{
  clearTimeout(resizeTimer)
  resizeTimer=setTimeout(()=>{drawCharts();drawFlows()},180)
 })
 syncNewForm()
 load()
 setInterval(()=>{
  if(document.hidden||!$('#auth').hidden||document.querySelector('dialog[open]'))return
  if(document.activeElement?.closest?.('#queue input'))return
  loadCases(true)
 },5000)
}

init()
