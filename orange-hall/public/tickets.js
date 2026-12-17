import {icon} from './icons.js'
import {finishVoice} from './voice.js'
import {attachDialogue} from './dialogue.js'
import {qrSvg} from './qr.js'

const kinds=['证件申办','宿舍报修','失物招领','窗口预约','进度查询']
const examples=['我要补办校园卡，卡片不慎遗失','3号楼502的空调不制冷','在图书馆捡到一把蓝色雨伞','预约明天上午十点补办校园卡']
const reasonChips=['卡片/证件不慎遗失，申请补办','卡片损坏或消磁，申请换新','紧急挂失，防止他人盗刷','实习/升学/奖学金需要开具证明']
const escape=x=>String(x).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
// Keep the API's stored field values compatible with previous appointments.
const title=k=>k==='窗口预约'?'服务预约':k==='办理窗口'?'预约服务':k
const display=value=>String(value).replace(/^[ABC]\d{2}\s+/,'')
export const shortcuts='<div class="services">'+kinds.map((k,i)=>
 `<button data-service="${k}">${icon(['card','wrench','search','clock','doc'][i])}${title(k)}</button>`).join('')+'</div>'

let currentFace=null
export function faceSession(){return currentFace}
function setFaceSession(next){
 currentFace=next||null
 document.dispatchEvent(new CustomEvent('hall:face',{detail:currentFace}))
}
export function adoptFaceSession(res){
 if(!res?.matched||!res?.student)return
 setFaceSession({
  student:res.student,
  face_token:res.face_token||currentFace?.face_token||'',
  similarity:res.similarity||currentFace?.similarity||0,
  face_ms:res.face_ms||currentFace?.face_ms||0,
 })
}
export function clearFaceSession(){
 const tok=currentFace?.face_token
 setFaceSession(null)
 if(tok){
  try{
   fetch('/face/logout',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({face_token:tok}),keepalive:true}).catch(()=>{})
  }catch{}
 }
}
export async function identifyFace(frameToken=''){
 const body=frameToken?{frame_token:frameToken}:{}
 const r=await fetch('/face/identify',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
 const res=await r.json()
 if(res.matched&&res.student)adoptFaceSession(res)
 return res
}
function b64ToBytes(b64){
 const bin=atob(b64)
 const bytes=new Uint8Array(bin.length)
 for(let i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i)
 return bytes
}
let scanBusy=false
export async function scanFaceWithPreview(heading='香橙派刷脸识别'){
 const dlg=document.querySelector('#faceScanDialog')
 if(!dlg||scanBusy)return identifyFace()
 const titleEl=dlg.querySelector('#faceScanTitle')
 const canvas=dlg.querySelector('#faceScanCanvas')
 const waitEl=dlg.querySelector('#faceScanWait')
 const stage=dlg.querySelector('#faceScanStage')
 const note=dlg.querySelector('#faceScanNote')
 const cancelBtn=dlg.querySelector('#faceScanCancel')
 const snapBtn=dlg.querySelector('#faceScanNow')
 const controller=new AbortController()
 let prevTs=null,readyCount=0,forceSnap=false,lastToken='',result=null,previewErrors=0
 titleEl.textContent=heading
 canvas.hidden=true
 waitEl.hidden=false
 stage.dataset.ready='false'
 note.dataset.ready='false'
 note.textContent='请面向香橙派摄像头，对准中央后自动识别。'
 snapBtn.disabled=false
 cancelBtn.onclick=()=>dlg.close()
 snapBtn.onclick=()=>{forceSnap=true}
 dlg.addEventListener('close',()=>controller.abort(),{once:true})
 scanBusy=true
 dlg.showModal()
 try{
  while(dlg.open&&!controller.signal.aborted){
   let frame=null
   try{
    const qs=prevTs!==null?`?since=${encodeURIComponent(prevTs)}`:''
    const res=await fetch('/face/preview'+qs,{cache:'no-store',signal:controller.signal})
    if(!res.ok)throw new Error(await res.text()||'preview failed')
    frame=await res.json()
    previewErrors=0
    if(!dlg.open||controller.signal.aborted)break
    if(!frame.unchanged&&frame.jpeg&&frame.frame_ts!==prevTs){
     const bitmap=await createImageBitmap(new Blob([b64ToBytes(frame.jpeg)],{type:'image/jpeg'}))
     try{
      if(!dlg.open||controller.signal.aborted)break
      if(canvas.width!==bitmap.width||canvas.height!==bitmap.height){
       canvas.width=bitmap.width
       canvas.height=bitmap.height
      }
      canvas.getContext('2d').drawImage(bitmap,0,0)
     }finally{bitmap.close()}
     canvas.hidden=false
     waitEl.hidden=true
     prevTs=frame.frame_ts
     if(frame.frame_token)lastToken=frame.frame_token
     readyCount=frame.ready?readyCount+1:0
     stage.dataset.ready=String(Boolean(frame.ready))
     note.dataset.ready=String(Boolean(frame.ready))
     note.textContent=frame.ready?'正脸已锁定，正在识别身份…':(frame.hint||'请面向香橙派摄像头…')
    }
   }catch(err){
    if(!dlg.open||controller.signal.aborted)break
    previewErrors+=1
    if(previewErrors>=3){
     // Fall back gracefully if camera preview isn't available
     result=await identifyFace()
     break
    }
    note.textContent='正在连接香橙派摄像头…'
   }
   if((frame?.ready&&readyCount>=1)||forceSnap){
    const useToken=forceSnap?lastToken:(frame?.frame_token||lastToken)
    forceSnap=false
    snapBtn.disabled=true
    note.dataset.ready='true'
    note.textContent='正在比对人脸特征…'
    try{
     const ident=await identifyFace(useToken)
     if(!dlg.open||controller.signal.aborted)break
     if(ident.matched){
      result=ident
      break
     }
     readyCount=0
     note.dataset.ready='false'
     note.textContent=(ident.message||'未匹配到已录入测试学生')+'（可调整正脸角度重试，或点右上角取消）'
     await new Promise(r=>setTimeout(r,1100))
    }catch{
     note.textContent='识别请求失败，正在重试…'
     await new Promise(r=>setTimeout(r,700))
    }finally{
     if(snapBtn.isConnected)snapBtn.disabled=false
    }
   }
   await new Promise(r=>setTimeout(r,80))
  }
 }finally{
  controller.abort()
  if(dlg.open)dlg.close()
  canvas.width=0
  canvas.height=0
  scanBusy=false
 }
 return result||{matched:false,cancelled:true,message:'已取消刷脸识别'}
}

async function api(op,data={}){
 const r=await fetch('/tickets/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
 if(!r.ok)throw Error(await r.text()||'服务暂不可用')
 return r.json()
}
async function faceApi(op,data={}){
 const r=await fetch('/face/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
 if(!r.ok)throw Error(await r.text()||'人脸服务暂不可用')
 return r.json()
}
const receipt=()=>Array.from(crypto.getRandomValues(new Uint8Array(10)),n=>n.toString(16).padStart(2,'0')).join('').toUpperCase()
const selectOptions=items=>'<option value="">请选择</option>'+items.map(x=>`<option value="${escape(x)}">${escape(display(x))}</option>`).join('')

export async function openTicket(root,kind,first,notice,hideComposer){
 const $=s=>root.querySelector(s)
 const button=(label,id)=>`<button class="go" id="${id}">${label}</button>`
 root.innerHTML=`<div class="casehead"><button data-tab="home">${icon('back')}首页</button><h2>${title(kind)}</h2><button data-action="finish">结束办理</button></div>
 <div id="work">正在读取业务…</div>`
 const work=$('#work')
 const error=e=>{if(root.isConnected)notice(e.message||'网络异常，请重试')}
 const run=async(b,fn)=>{
  b.disabled=true
  try{await fn()}catch(e){error(e)}finally{
   if(b.id==='create'&&b.isConnected)dialogue.show()
   else b.disabled=false
  }
 }
 function result(item,code){
  if(!root.isConnected)return
  root.stopTurn?.()
  hideComposer()
  const base=window.hallShareOrigin||''
  const qrPayload=base?base+'/?lookup='+code:code
  let qrMarkup=''
  try{qrMarkup=qrSvg(qrPayload,'工单查询码二维码')}catch{}
  const hasFace=Boolean(item.fields?.刷脸核验)
  root.innerHTML=`<div class="casehead"><h2>${title(item.kind)} · #${item.id}</h2><button data-action="finish">结束办理</button></div>
  <div class="receipt"><div class="receipt-wrap"><div class="receipt-main"><b>${item.state}</b><p>${hasFace?'已关联您的刷脸身份，下次直接刷脸即可查看进度，也可保存下方查询码。':'仅在本系统有效。请保存查询码，凭码查看详情。离开前请点结束办理。'}</p><strong>${code.match(/.{4}/g).join(' ')}</strong>
  <div class="receipt-ops"><button type="button" id="copyCode">复制查询码</button>${qrMarkup?'<button type="button" id="bigQr">'+icon('qr')+'放大二维码</button>':''}${hasFace?'<button type="button" id="myTicketsBtn">'+icon('face')+'查看我的全部工单</button>':''}</div></div>
  ${qrMarkup?`<button type="button" class="receipt-qr" id="qrThumb" aria-label="放大查询码二维码" title="点击放大二维码">${qrMarkup}</button>`:''}</div></div>
  <p class="caseinfo">${Object.entries(item.fields).map(([k,v])=>escape(title(k))+' · '+escape(k==='办理窗口'?display(v):v)).join('<br>')}</p>
  <ol>${item.history.map(([t,s,n])=>`<li><b>${s}</b>　${t}<p>${escape(n)}</p></li>`).join('')}</ol>
  <div class="casebar">${button('刷新进度','again')}${item.cancel?'<button id="cancelCase">取消申请</button>':''}</div>`
  root.parentNode.scrollTop=0
  $('#copyCode').onclick=async()=>{
   try{await navigator.clipboard.writeText(code);notice('查询码已复制。')}
   catch{notice('当前浏览器不支持自动复制，请手动记录或扫码保存。')}
  }
  if($('#myTicketsBtn'))$('#myTicketsBtn').onclick=()=>openTicket(root,'进度查询','__face__',notice,hideComposer)
  const openQr=()=>document.dispatchEvent(new CustomEvent('hall:qr',{detail:{
   title:'扫码保存回执查询码',
   subtitle:`${title(item.kind)} · #${item.id}（${item.state}）`,
   payload:qrPayload,
   hint:base?'同局域网/校园网手机扫码即可打开进度查询页；若无法访问局域网可切换下方纯文字查询码。':'手机扫码直接识别 20 位查询码，后续在首页「进度查询」输入即可。',
   altPayload:base?code:'',
   altLabel:'切换为纯文字查询码',
   primaryLabel:'切换为局域网查询链接',
   copyText:code
  }}))
  if($('#bigQr'))$('#bigQr').onclick=openQr
  if($('#qrThumb'))$('#qrThumb').onclick=openQr
  $('#again').onclick=e=>run(e.target,async()=>result(await api('lookup',{code}),code))
  if(item.cancel)$('#cancelCase').onclick=e=>{
   if(confirm('确认取消这笔申请？'))run(e.target,async()=>result(await api('cancel',{code}),code))
  }
 }
 if(kind===kinds[4]){
  work.innerHTML=`<div class="face-lookup-box">
   <div class="face-lookup-head">
    <div><b>刷脸查我的工单</b><p>无需记忆 20 位查询码，通过香橙派摄像头识别身份后自动列出您名下的全部申办与报修进度。</p></div>
    <div class="face-lookup-ops"><button type="button" id="faceLookup" class="face-btn">${icon('face')}<span>${currentFace?'刷新我的工单':'刷脸查询'}</span></button>${currentFace?'<button type="button" id="faceRescan" class="face-sub">重新刷脸</button>':''}</div>
   </div>
   <div id="faceLookupStatus" role="status"></div>
   <div id="myTicketList" class="mytickets"></div>
  </div>
  <div class="code-lookup-box"><p>或输入提交时保存的 20 位查询码查看单笔详情：</p>
  <label>查询码<input id="receipt" autocomplete="off" maxlength="28" placeholder="20 位字母和数字"></label>${button('查询进度','lookup')}</div>`
  const renderMine=data=>{
   const list=$('#myTicketList'),status=$('#faceLookupStatus')
   const stu=data.student
   const pct=data.similarity?` · 相似度 ${Math.round(data.similarity*100)}%`:''
   const ms=data.face_ms?` · ${data.face_ms}ms`:''
   status.className='face-ok'
   status.textContent=`已核验：${stu.name}（${stu.student_no}${stu.college?' · '+stu.college:''}${pct}${ms}），共 ${data.items.length} 笔工单`
   if(!data.items.length){
    list.innerHTML='<p class="mytickets-empty">您名下暂无刷脸关联的工单。现在可以直接办理校园卡/学生证申办或宿舍报修。</p><div class="mytickets-quick"><button type="button" data-service="证件申办">去办理校园卡/学生证</button><button type="button" data-service="宿舍报修">去提交宿舍报修</button></div>'
    return
   }
   list.innerHTML=data.items.map(item=>{
    const isPickup=item.kind==='证件申办'&&item.state==='可领取'
    const biz=item.fields?.办理业务||title(item.kind)
    const pickupText=isPickup?`【武理电子领证凭证】#${item.id} ${biz}｜${stu.name}(${stu.student_no})｜状态：可领取｜领取点：南湖立德楼1楼学生事务大厅`:''
    let passQr=''
    if(isPickup){try{passQr=qrSvg(pickupText,'电子领证二维码')}catch{}}
    const pickupBlock=isPickup?`<div class="pickup-pass">
     <div class="pickup-info">
      <span class="pickup-badge">电子领证凭证</span>
      <strong>取件号 #${item.id} · ${escape(biz)}</strong>
      <p>领取地点：南湖校区南院 · 立德楼 1 楼学生事务大厅（凭本人刷脸或扫码核验领取）</p>
      <div class="pickup-ops">
       <button type="button" class="pickup-qr-btn" data-pass-qr="${escape(pickupText)}" data-pass-title="电子领证凭证 · #${item.id}" data-pass-sub="${escape(biz+' · '+stu.name+'（'+stu.student_no+'）')}">${icon('qr')}放大领证码</button>
       <button type="button" class="pickup-nav-btn" data-pass-nav="${biz.includes('学生证')?'B04':biz.includes('在读')?'A03':'B01'}">${icon('map')}导航去领证</button>
      </div>
     </div>
     ${passQr?`<button type="button" class="pickup-qr" data-pass-qr="${escape(pickupText)}" data-pass-title="电子领证凭证 · #${item.id}" data-pass-sub="${escape(biz+' · '+stu.name+'（'+stu.student_no+'）')}" aria-label="放大电子领证二维码">${passQr}</button>`:''}
    </div>`:''
    return `<article class="mycard${isPickup?' mycard-pickup':''}" data-tid="${item.id}">
    <div class="mycard-head"><strong>#${item.id} · ${escape(title(item.kind))}</strong><span class="state-chip state-${item.state==='已取消'||item.state==='已驳回'?'off':item.state==='可领取'||item.state==='已修复'||item.state==='已归还'||item.state==='已办结'?'done':'live'}">${escape(item.state)}</span></div>
    ${pickupBlock}
    <p class="mycard-fields">${Object.entries(item.fields).filter(([k])=>k!=='刷脸核验').map(([k,v])=>`${escape(title(k))}：${escape(k==='办理窗口'?display(v):v)}`).join('　|　')}</p>
    <ol class="mycard-hist">${item.history.map(([t,s,n])=>`<li><b>${escape(s)}</b> ${escape(t)} — ${escape(n)}</li>`).join('')}</ol>
    ${item.cancel?`<div class="mycard-ops"><button type="button" class="face-cancel" data-face-cancel="${item.id}">取消该申请</button></div>`:''}
   </article>`
   }).join('')
  }
  const queryByFace=async(fresh=false)=>{
   const btn=$('#faceLookup'),status=$('#faceLookupStatus')
   btn.disabled=true
   if($('#faceRescan'))$('#faceRescan').disabled=true
   status.className=''
   try{
    let body
    if(fresh||!currentFace?.face_token){
     status.textContent='请面向香橙派摄像头完成刷脸核验…'
     const scanned=await scanFaceWithPreview('刷脸查我的工单')
     if(!root.isConnected)return
     if(!scanned.matched){
      status.className='face-warn'
      status.textContent=scanned.cancelled?'已取消刷脸查询':(scanned.message||'未识别到已录入测试学生')
      return
     }
     body={face_token:scanned.face_token}
    }else{
     status.textContent='正在刷新您的工单进度…'
     body={face_token:currentFace.face_token}
    }
    const data=await faceApi('tickets',body)
    if(!root.isConnected)return
    if(!data.matched){
     status.className='face-warn'
     status.textContent=data.message||'未识别到已录入测试学生'
     $('#myTicketList').innerHTML=''
     return
    }
    adoptFaceSession(data)
    renderMine(data)
   }catch(err){
    if(root.isConnected){status.className='face-warn';status.textContent=err.message||'刷脸查询失败，请重试'}
   }finally{
    if(btn.isConnected)btn.disabled=false
    if($('#faceRescan'))$('#faceRescan').disabled=false
   }
  }
  $('#faceLookup').onclick=()=>queryByFace(false)
  if($('#faceRescan'))$('#faceRescan').onclick=()=>queryByFace(true)
  $('#myTicketList').addEventListener('click',async e=>{
   const qrBtn=e.target.closest('[data-pass-qr]')
   if(qrBtn){
    document.dispatchEvent(new CustomEvent('hall:qr',{detail:{
     title:qrBtn.dataset.passTitle||'电子领证凭证',
     subtitle:qrBtn.dataset.passSub||'',
     payload:qrBtn.dataset.passQr,
     hint:'到南湖立德楼 1 楼学生事务大厅出示此二维码或刷脸即可核验领取。',
     copyText:qrBtn.dataset.passQr
    }}))
    return
   }
   const navBtn=e.target.closest('[data-pass-nav]')
   if(navBtn){
    document.dispatchEvent(new CustomEvent('hall:nav-place',{detail:{placeId:navBtn.dataset.passNav}}))
    return
   }
   const b=e.target.closest('[data-face-cancel]')
   if(!b||!currentFace?.face_token)return
   const id=Number(b.dataset.faceCancel)
   if(!confirm(`确认取消 #${id} 申请？`))return
   b.disabled=true
   try{
    await faceApi('tickets/cancel',{face_token:currentFace.face_token,id})
    await queryByFace(false)
   }catch(err){
    error(err)
    if(b.isConnected)b.disabled=false
   }
  })
  $('#lookup').onclick=e=>run(e.target,async()=>{
   const code=$('#receipt').value.replace(/\s/g,'').toUpperCase()
   result(await api('lookup',{code}),code)
  })
  $('#receipt').onkeydown=e=>{if(e.key==='Enter')$('#lookup').click()}
  if(first==='__face__'||(currentFace?.face_token&&!first)){
   queryByFace(false)
  }else if(first&&/^[A-F0-9]{20}$/i.test(first.replace(/\s/g,''))){
   $('#receipt').value=first.replace(/\s/g,'').toUpperCase()
   $('#lookup').click()
  }
  return
 }
 let opts
 try{opts=await api('options')}catch(e){if(root.isConnected)finishVoice();work.textContent=e.message+'，请返回首页重试';return}
 if(!root.isConnected)return
 const code=receipt()
 const keys=opts.fields[kind]
 const cert=kind==='证件申办',lost=kind==='失物招领',book=kind==='窗口预约'
 const choices={...opts.choices,办理窗口:opts.windows,预约时间:[]}
 choices.登记类型=['寻物','招领']
 work.innerHTML=`<div class="speechTip">
 <div class="turnhead"><b>小橙帮你办</b><small id="filled"></small>
 <button id="readPrompt">${icon('sound')}<span>朗读</span></button></div>
 <p id="next" role="status"></p><p id="heard">试着说「${examples[kinds.indexOf(kind)]}」</p>
 <details id="conversation" hidden><summary>本次对话</summary><ol id="turns"></ol></details></div>
 <div class="facebar"><button type="button" id="faceFill" class="face-btn">${icon('face')}<span>${currentFace?'重新刷脸核验':'刷脸自动填表'}</span></button><span id="faceStatus" role="status">${cert?'对准香橙派摄像头，一键自动填入数据库中的学号、姓名与学院。':'对准香橙派摄像头，自动填入学生信息并绑定工单进度查询。'}</span></div>
 ${lost?'<details id="lostList"><summary>查看招领公告，申请认领</summary><input id="keyword" placeholder="搜索物品或地点" autocomplete="off"><div id="found"></div></details>':''}
 <div class="casegrid">${keys.map(k=>`<label>${title(k)}${choices[k]?`<select name="${k}">${selectOptions(choices[k])}</select>`:`<input name="${k}" autocomplete="off" maxlength="${['物品','地点','宿舍位置','学号'].includes(k)?32:k==='姓名'?40:k==='所属学院'?60:120}">`}</label>`).join('')}</div>
 ${cert?`<div class="reason-chips"><span>快捷原因：</span>${reasonChips.map(r=>`<button type="button" class="reason-chip" data-reason="${escape(r)}">${escape(r)}</button>`).join('')}</div>`:''}
 <p class="caution">仅在本系统内登记，不会提交给学校。请勿填写真实个人信息。${cert?'刷脸核验提交后，可直接在前台「进度查询」刷脸查看制证与领取进度。':lost?'招领受理后公开物品和地点，特征仅供核验。':book?'仅开放未来七天工作日整点，每项服务每时段一人。':''}</p>
 <div class="casebar">${button('确认提交','create')}</div>`
 const field=k=>$('[name="'+k+'"]')
 const values=()=>Object.fromEntries(keys.map(k=>[k,field(k).value.trim()]))
 let ref,faceTag='',activeFaceToken=''
 function slots(){
  const time=field('预约时间'),old=time.value
  time.innerHTML=selectOptions(opts.slots.filter(s=>!opts.busy.includes(field('办理窗口').value.split(' ')[0]+'|'+s)))
  time.value=old
 }
 if(book){slots();field('办理窗口').onchange=slots}
 const dialogue=attachDialogue({root,kind,options:opts,field,values,slots,notice})

 function applyStudent(stu,similarity=0,faceMs=0,faceTok=''){
  const status=$('#faceStatus')
  const pct=similarity?` · 相似度 ${Math.round(similarity*100)}%`:''
  const timing=faceMs?` · ${faceMs}ms`:''
  faceTag=`${stu.name}（${stu.student_no}${stu.college?' · '+stu.college:''}）`
  activeFaceToken=faceTok||''
  let filledNote='已绑定申请人身份核验与工单追踪'
  const mark=(k,val)=>{
   const el=field(k)
   if(!el||!val)return false
   el.value=val
   el.classList.add('autofilled')
   return true
  }
  if(cert){
   const filled=[]
   if(mark('学号',stu.student_no))filled.push('学号')
   if(mark('姓名',stu.name))filled.push('姓名')
   if(mark('所属学院',stu.college||'未登记学院'))filled.push('学院')
   filledNote=`已自动填入${filled.join('、')}`
  }else if(kind==='宿舍报修'&&stu.dorm){
   mark('宿舍位置',stu.dorm)
   filledNote=`已自动填入宿舍「${stu.dorm}」`
  }else if(kind==='失物招领'&&stu.dorm&&!field('地点').value.trim()){
   mark('地点',stu.dorm)
   filledNote=`已预填地点「${stu.dorm}」（可修改）`
  }
  status.className='face-ok'
  status.textContent=`已识别：${stu.name}（${stu.student_no}${pct}${timing}），${filledNote}`
  const btnSpan=$('#faceFill span')
  if(btnSpan)btnSpan.textContent='重新刷脸核验'
 }

 if(cert){
  root.querySelectorAll('[data-reason]').forEach(btn=>{
   btn.onclick=()=>{
    const el=field('办理原因')
    el.value=btn.dataset.reason
    el.classList.add('autofilled')
    dialogue.show()
   }
  })
 }

 $('#faceFill').onclick=async e=>{
  const btn=e.currentTarget,status=$('#faceStatus')
  btn.disabled=true
  status.className=''
  status.textContent='请面向香橙派摄像头完成刷脸核验…'
  try{
   const res=await scanFaceWithPreview('刷脸自动填表')
   if(!root.isConnected)return
   if(!res.matched){
    status.className='face-warn'
    status.textContent=res.cancelled?'已取消刷脸核验，可重新点击或手动填写':(res.message||'未识别到已录入测试学生')
    return
   }
   applyStudent(res.student,res.similarity,res.face_ms,res.face_token)
   dialogue.show()
  }catch{
   if(root.isConnected){status.className='face-warn';status.textContent='人脸识别服务暂不可用，请直接手动或语音填写'}
  }finally{
   if(btn.isConnected)btn.disabled=false
  }
 }
 if(lost){
  $('#lostList').ontoggle=async()=>{
   if(!$('#lostList')?.open)return
   try{
    const {items}=await api('lost')
    const render=()=>{
     const list=$('#found')
     list.replaceChildren()
     for(const item of items){
      if(!(item.item+item.location).includes($('#keyword').value.trim()))continue
      const b=document.createElement('button')
      b.textContent='#'+item.id+' · '+item.item+' · '+item.location+'　申请认领'
      b.onclick=()=>{
       ref=String(item.id)
       field('登记类型').innerHTML='<option>认领</option>'
       field('物品').value=item.item
       field('地点').value=item.location
       field('物品').readOnly=field('地点').readOnly=true
       field('特征说明').value=''
       $('#lostList').open=false
       $('#lostList summary').textContent='认领招领单 #'+ref+' · 点击更换'
       dialogue.reset()
      }
      list.append(b)
     }
     if(!list.childElementCount)list.textContent='暂无匹配的招领公告'
    }
    if(root.isConnected){$('#keyword').oninput=render;render()}
   }catch(e){error(e)}
  }
 }

 // If the user already scanned their face on this kiosk session, prefill immediately!
 if(currentFace?.student){
  applyStudent(currentFace.student,currentFace.similarity,currentFace.face_ms,currentFace.face_token)
 }
 if(cert&&first&&choices.办理业务.includes(first)){
  field('办理业务').value=first
  field('办理业务').classList.add('autofilled')
  dialogue.show(true)
 }else if(first){
  root.fill(first)
 }else{
  dialogue.show(true)
 }
 // Cancellation and submission never run from the speech callback.

 $('#create').onclick=e=>run(e.target,async()=>{
  dialogue.interrupt()
  const fields=values()
  const missing=keys.find(k=>!fields[k])
  if(missing){field(missing).focus();dialogue.show();return}
  if(ref)fields.关联招领单=ref
  if(faceTag)fields.刷脸核验=faceTag
  const payload={kind,fields,code}
  if(activeFaceToken)payload.face_token=activeFaceToken
  try{result(await api('create',payload),code)}
  catch(err){
   if(book&&root.isConnected){opts=await api('options');slots();dialogue.show()}
   throw err
  }
 })
}
