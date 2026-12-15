import {icon} from './icons.js'
import {extract} from './fill.js'

const kinds=['宿舍报修','失物招领','窗口预约','进度查询']
const examples=['3号楼502的空调不制冷','在图书馆捡到一把蓝色雨伞','预约明天上午十点去校园卡窗口补办']
const escape=x=>String(x).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
export const shortcuts='<div class="services">'+kinds.map((k,i)=>
 `<button data-service="${k}">${icon(['wrench','search','clock','doc'][i])}${k}</button>`).join('')+'</div>'

async function api(op,data={}){
 const r=await fetch('/tickets/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
 if(!r.ok)throw Error(await r.text()||'服务暂不可用')
 return r.json()
}
const receipt=()=>Array.from(crypto.getRandomValues(new Uint8Array(10)),n=>n.toString(16).padStart(2,'0')).join('').toUpperCase()
const selectOptions=items=>'<option value="">请选择</option>'+items.map(x=>`<option>${escape(x)}</option>`).join('')

export async function openTicket(root,kind,first,notice,hideComposer){
 const $=s=>root.querySelector(s)
 const button=(label,id)=>`<button class="go" id="${id}">${label}</button>`
 root.innerHTML=`<div class="casehead"><button data-tab="home">${icon('back')}首页</button><h2>${kind}</h2><button data-action="finish">结束办理</button></div>
 <div id="work">正在读取业务…</div>`
 const work=$('#work')
 const error=e=>{if(root.isConnected)notice(e.message||'网络异常，请重试')}
 const run=async(b,fn)=>{
  b.disabled=true
  try{await fn()}catch(e){error(e)}finally{b.disabled=false}
 }
 function result(item,code){
  if(!root.isConnected)return
  hideComposer()
  root.innerHTML=`<div class="casehead"><h2>${item.kind} · #${item.id}</h2><button data-action="finish">结束办理</button></div>
  <div class="receipt"><b>${item.state}</b><p>请保存查询码，凭码可查看详情。离开前请点结束办理。</p><strong>${code.match(/.{4}/g).join(' ')}</strong></div>
  <p class="caseinfo">${Object.entries(item.fields).map(([k,v])=>escape(k)+' · '+escape(v)).join('<br>')}</p>
  <ol>${item.history.map(([t,s,n])=>`<li><b>${s}</b>　${t}<p>${escape(n)}</p></li>`).join('')}</ol>
  <div class="casebar">${button('刷新进度','again')}${item.cancel?'<button id="cancelCase">取消申请</button>':''}</div>`
  root.parentNode.scrollTop=0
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
  return
 }
 let opts
 try{opts=await api('options')}catch(e){work.textContent=e.message+'，请返回首页重试';return}
 if(!root.isConnected)return
 const code=receipt()
 const keys=opts.fields[kind]
 const lost=kind===kinds[1],book=kind===kinds[2]
 const choices={...opts.choices,办理窗口:opts.windows,预约时间:[]}
 choices.登记类型=['寻物','招领']
 work.innerHTML=`<div class="speechTip"><b>语音填表</b>　试着说「${examples[kinds.indexOf(kind)]}」<p id="heard"></p></div>
 ${lost?'<details><summary>查看招领公告，申请认领</summary><input id="keyword" placeholder="搜索物品或地点" autocomplete="off"><div id="found"></div></details>':''}
 <div class="casegrid">${keys.map(k=>`<label>${k}${choices[k]?`<select name="${k}">${selectOptions(choices[k])}</select>`:`<input name="${k}" autocomplete="off" maxlength="${['物品','地点','宿舍位置'].includes(k)?32:120}">`}</label>`).join('')}</div>
 <p id="next" role="status"></p><p class="caution">课程演示 · 请勿填写真实个人信息。${lost?'招领受理后公开物品和地点，特征仅供核验。':book?'仅开放未来七天工作日整点，每窗口每时段一人。':''}</p>
 <div class="casebar">${button('确认提交','create')}</div>`
 const field=k=>$('[name="'+k+'"]')
 const values=()=>Object.fromEntries(keys.map(k=>[k,field(k).value.trim()]))
 let ref
 function slots(){
  const time=field('预约时间'),old=time.value
  time.innerHTML=selectOptions(opts.slots.filter(s=>!opts.busy.includes(field('办理窗口').value.split(' ')[0]+'|'+s)))
  time.value=old
 }
 if(book){slots();field('办理窗口').onchange=slots}
 function hint(){
  const key=keys.find(k=>!field(k).value.trim())
  $('#next').textContent=key?'请补充'+key+'，可继续说话或手动填写。':'信息已填好，请核对后提交。'
 }
 work.oninput=hint
 work.onchange=hint
 if(lost){
  $('details').ontoggle=async()=>{
   if(!$('details')?.open)return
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
       $('details').open=false
       $('summary').textContent='认领招领单 #'+ref+' · 点击更换'
       hint()
      }
      list.append(b)
     }
     if(!list.childElementCount)list.textContent='暂无匹配的招领公告'
    }
    if(root.isConnected){$('#keyword').oninput=render;render()}
   }catch(e){error(e)}
  }
 }
 root.fill=text=>{
  const before=values()
  const parsed=extract(kind,text,opts,before)
  const missing=keys.filter(k=>!before[k])
  if(!Object.keys(parsed).length&&missing.length===1&&!choices[missing[0]]){
   parsed[missing[0]]=text
  }
  $('#heard').textContent='识别内容 · '+text
  for(const [k,v] of Object.entries(parsed)){
   const f=field(k)
   if(ref&&k!=='特征说明')continue
   f.value=v.slice(0,f.maxLength>0?f.maxLength:120)
   if(k==='办理窗口')slots()
  }
  hint()
  if(!Object.keys(parsed).length)$('#next').textContent='没有匹配到字段，请参考示例或手动填写。'
  if('预约时间' in parsed&&!field('预约时间').value)$('#next').textContent='时间不完整或该时段不可用，请手动选择空闲时段。'
 }
 hint()
 if(first)root.fill(first)
 // Cancellation and submission never run from the speech callback.

 $('#create').onclick=e=>run(e.target,async()=>{
  const fields=values()
  const missing=keys.find(k=>!fields[k])
  if(missing){field(missing).focus();hint();return}
  if(ref)fields.关联招领单=ref
  try{result(await api('create',{kind,fields,code}),code)}
  catch(err){
   if(book&&root.isConnected){opts=await api('options');slots();hint()}
   throw err
  }
 })
}
