import {icon} from './icons.js'
import {finishVoice} from './voice.js'
import {attachDialogue} from './dialogue.js'
import {qrSvg} from './qr.js'

const kinds=['宿舍报修','失物招领','窗口预约','进度查询']
const examples=['3号楼502的空调不制冷','在图书馆捡到一把蓝色雨伞','预约明天上午十点补办校园卡']
const escape=x=>String(x).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
// Keep the API's stored field values compatible with previous appointments.
const title=k=>k==='窗口预约'?'服务预约':k==='办理窗口'?'预约服务':k
const display=value=>String(value).replace(/^[ABC]\d{2}\s+/,'')
export const shortcuts='<div class="services">'+kinds.map((k,i)=>
 `<button data-service="${k}">${icon(['wrench','search','clock','doc'][i])}${title(k)}</button>`).join('')+'</div>'

async function api(op,data={}){
 const r=await fetch('/tickets/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
 if(!r.ok)throw Error(await r.text()||'服务暂不可用')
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
  root.innerHTML=`<div class="casehead"><h2>${title(item.kind)} · #${item.id}</h2><button data-action="finish">结束办理</button></div>
  <div class="receipt"><div class="receipt-wrap"><div class="receipt-main"><b>${item.state}</b><p>仅在本系统有效。请保存查询码，凭码查看详情。离开前请点结束办理。</p><strong>${code.match(/.{4}/g).join(' ')}</strong>
  <div class="receipt-ops"><button type="button" id="copyCode">复制查询码</button>${qrMarkup?'<button type="button" id="bigQr">'+icon('qr')+'放大二维码</button>':''}</div></div>
  ${qrMarkup?`<button type="button" class="receipt-qr" id="qrThumb" aria-label="放大查询码二维码" title="点击放大二维码">${qrMarkup}</button>`:''}</div></div>
  <p class="caseinfo">${Object.entries(item.fields).map(([k,v])=>escape(title(k))+' · '+escape(k==='办理窗口'?display(v):v)).join('<br>')}</p>
  <ol>${item.history.map(([t,s,n])=>`<li><b>${s}</b>　${t}<p>${escape(n)}</p></li>`).join('')}</ol>
  <div class="casebar">${button('刷新进度','again')}${item.cancel?'<button id="cancelCase">取消申请</button>':''}</div>`
  root.parentNode.scrollTop=0
  $('#copyCode').onclick=async()=>{
   try{await navigator.clipboard.writeText(code);notice('查询码已复制。')}
   catch{notice('当前浏览器不支持自动复制，请手动记录或扫码保存。')}
  }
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
 if(kind===kinds[3]){
  work.innerHTML=`<p>输入提交时保存的查询码，查看处理意见或取消申请。</p><label>查询码<input id="receipt" autocomplete="off" maxlength="28" placeholder="20 位字母和数字"></label>${button('查询进度','lookup')}`
  $('#lookup').onclick=e=>run(e.target,async()=>{
   const code=$('#receipt').value.replace(/\s/g,'').toUpperCase()
   result(await api('lookup',{code}),code)
  })
  $('#receipt').onkeydown=e=>{if(e.key==='Enter')$('#lookup').click()}
  if(first&&/^[A-F0-9]{20}$/i.test(first.replace(/\s/g,''))){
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
 const lost=kind===kinds[1],book=kind===kinds[2]
 const choices={...opts.choices,办理窗口:opts.windows,预约时间:[]}
 choices.登记类型=['寻物','招领']
 work.innerHTML=`<div class="speechTip">
 <div class="turnhead"><b>小橙帮你办</b><small id="filled"></small>
 <button id="readPrompt">${icon('sound')}<span>朗读</span></button></div>
 <p id="next" role="status"></p><p id="heard">试着说「${examples[kinds.indexOf(kind)]}」</p>
 <details id="conversation" hidden><summary>本次对话</summary><ol id="turns"></ol></details></div>
 <div class="facebar"><button type="button" id="faceFill" class="face-btn">${icon('face')}<span>刷脸自动填表（昇腾 NPU）</span></button><span id="faceStatus" role="status"></span></div>
 ${lost?'<details id="lostList"><summary>查看招领公告，申请认领</summary><input id="keyword" placeholder="搜索物品或地点" autocomplete="off"><div id="found"></div></details>':''}
 <div class="casegrid">${keys.map(k=>`<label>${title(k)}${choices[k]?`<select name="${k}">${selectOptions(choices[k])}</select>`:`<input name="${k}" autocomplete="off" maxlength="${['物品','地点','宿舍位置'].includes(k)?32:120}">`}</label>`).join('')}</div>
 <p class="caution">仅在本系统内登记，不会提交给学校。请勿填写真实个人信息。${lost?'招领受理后公开物品和地点，特征仅供核验。':book?'仅开放未来七天工作日整点，每项服务每时段一人。':''}</p>
 <div class="casebar">${button('确认提交','create')}</div>`
 const field=k=>$('[name="'+k+'"]')
 const values=()=>Object.fromEntries(keys.map(k=>[k,field(k).value.trim()]))
 let ref,faceTag=''
 function slots(){
  const time=field('预约时间'),old=time.value
  time.innerHTML=selectOptions(opts.slots.filter(s=>!opts.busy.includes(field('办理窗口').value.split(' ')[0]+'|'+s)))
  time.value=old
 }
 if(book){slots();field('办理窗口').onchange=slots}
 const dialogue=attachDialogue({root,kind,options:opts,field,values,slots,notice})
 $('#faceFill').onclick=async e=>{
  const btn=e.currentTarget,status=$('#faceStatus')
  btn.disabled=true
  status.className=''
  status.textContent='请正对香橙派摄像头，正在通过昇腾 NPU 识别…'
  try{
   const r=await fetch('/face/identify',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})
   const res=await r.json()
   if(!root.isConnected)return
   if(!res.matched){
    status.className='face-warn'
    status.textContent=res.message||'未识别到已录入测试学生'
    return
   }
   const stu=res.student
   const pct=Math.round((res.similarity||0)*100)
   const timing=res.npu_ms?` · NPU ${res.npu_ms}ms`:''
   faceTag=`${stu.name}（${stu.student_no}${stu.college?' · '+stu.college:''}）`
   let filledNote='已绑定申请人身份核验'
   if(kind==='宿舍报修'&&stu.dorm){
    field('宿舍位置').value=stu.dorm
    field('宿舍位置').classList.add('autofilled')
    filledNote=`已自动填入宿舍「${stu.dorm}」`
   }else if(kind==='失物招领'&&stu.dorm&&!field('地点').value.trim()){
    field('地点').value=stu.dorm
    field('地点').classList.add('autofilled')
    filledNote=`已预填地点「${stu.dorm}」（可修改）`
   }
   status.className='face-ok'
   status.textContent=`已识别：${stu.name}（${stu.student_no} · 相似度 ${pct}%${timing}），${filledNote}`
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
 if(first)root.fill(first)
 else dialogue.show(true)
 // Cancellation and submission never run from the speech callback.

 $('#create').onclick=e=>run(e.target,async()=>{
  dialogue.interrupt()
  const fields=values()
  const missing=keys.find(k=>!fields[k])
  if(missing){field(missing).focus();dialogue.show();return}
  if(ref)fields.关联招领单=ref
  if(faceTag)fields.刷脸核验=faceTag
  try{result(await api('create',{kind,fields,code}),code)}
  catch(err){
   if(book&&root.isConnected){opts=await api('options');slots();dialogue.show()}
   throw err
  }
 })
}
