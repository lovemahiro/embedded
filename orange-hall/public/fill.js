import {points,campuses} from './campus.js'
// Only ambiguous utterances go to the board's local interpretation endpoint.
// The mutable draft, pending date/room and dialogue belong to one form.
export function intent(text){
 if(/怎么|如何|在哪|哪里|材料|能不能|可以吗|几点开放|路线|去哪个/.test(text))return
 if(/查.{0,6}(进度|工单|申请|预约)/.test(text))return '进度查询'
 if(/报修|宿舍.*(坏了|漏水|不制冷|断电|维修|修一下)|空调.*(坏了|不制冷)|帮我修/.test(text))return '宿舍报修'
 if(/预约|约个窗口/.test(text))return '窗口预约'
 if(/^(?:我要|我想|帮我|给我|申请|登记|办理|在线|自助).{0,6}(?:补办|补|挂失|办|办理|改|变更|开|开具).{0,6}(?:校园卡|一卡通|饭卡|学生证|乘车区间|在读证明)|(?:补办|挂失)(?:校园卡|一卡通|饭卡|学生证)|学生证补办|校园卡补办|校园卡挂失|在读证明开具|办理(?:校园卡|学生证)/.test(text))return '证件申办'
 if(/捡到|拾到|寻物|失物招领|弄丢|(?:手机|耳机|钱包|雨伞|钥匙|书包)丢了|丢了.+(包|伞|钥匙|耳机|手机|卡)|寻找失物/.test(text))return '失物招领'
}

function number(value){
 const digits=s=>s.replace(/[零〇一二两三四五六七八九幺]/g,c=>'0012234567891'['零〇一二两三四五六七八九幺'.indexOf(c)])
 const [t,u]=digits(value).split('十')
 return u===undefined?t:String(Number(t||1)*10+Number(u||0))
}

function address(q,previous,memo,fields){
 // SenseVoice occasionally transcribes a room suffix as the homophone 式.
 q=q.replace(/(\d{3,5})[式市事]$/,'$1室')
 const building=s=>s?.match(/(?:[东西南北]区)?\d{1,3}号?[栋楼幢]/)?.[0].replace(/号?[栋楼幢]$/,'号楼')
 const room=s=>s?.match(/(\d{3,5})(?:室|房间|寝室|房|$)/)?.[1]
 const block=building(q)
 const unit=room(q)||q.match(/号?[栋楼幢](?:宿舍楼?|的|房间)?(\d{3,5})/)?.[1]
 if(!block&&!unit)return
 memo.block=block||memo.block||building(previous)
 memo.unit=unit||memo.unit||room(previous)
 fields.宿舍位置=memo.block&&memo.unit?memo.block+memo.unit+'室':''
}

function appointment(q,today,previous,memo,fields){
 const day=q.match(/今天|明天|后天/)?.[0]
 const date=q.match(/(\d{1,2})月(\d{1,2})[日号]/)
 const hour=q.match(/(\d{1,2})(?:点|时|[:：])/)
 const week=q.match(/(下)?(?:星期|周)([一二三四五六日天1-7])/)
 const period=q.match(/上午|下午|早上|晚上|中午/)?.[0]
 if(!day&&!date&&!hour&&!period&&!week)return
 let d=memo.date||previous?.slice(0,10)
 let time=memo.time||previous?.slice(-5)
 if(day)d=new Date(Date.parse(today)+['今天','明天','后天'].indexOf(day)*86400000).toISOString().slice(0,10)
 if(week){
  const now=Date.parse(today)
  const target=Number(week[2])||Math.min(7,'一二三四五六日天'.indexOf(week[2])+1)
  let offset=target-(new Date(now).getUTCDay()||7)
  if(week[1]||offset<0)offset+=7
  d=new Date(now+offset*86400000).toISOString().slice(0,10)
 }
 if(date){
  const md=date[1].padStart(2,'0')+'-'+date[2].padStart(2,'0')
  d=String(+today.slice(0,4)+(md<today.slice(5)?1:0))+'-'+md
 }
 if(period)memo.period=period
 if(hour){
  let h=Number(hour[1])
  if(h<12&&/下午|晚上|中午/.test(memo.period))h+=12
  time=String(h).padStart(2,'0')+':00'
 }else if(period)time=''
 // Never round a requested half-hour down to a bookable whole hour.
 const invalid=/半|刻|点(?:[1-9一二三四五六七八九十]|0[1-9])|[:：](?!00)|晚上/.test(q)
 if(invalid)time=''
 memo.date=d;memo.time=time;memo.invalid=invalid
 fields.预约时间=d&&time?d+' '+time:''
}

export function extract(kind,text,options,previous,memo={}){
 const clean=text.trim().replace(/[，,。！!？?]+$/,'')
 const correction=/改成|改到|改为|说错了|更正|换成|不是.+是/.test(clean)
 const reply=clean.split(/改成|改到|改为|说错了|更正为?|换成|不是.+[，, ]?是/).pop().replace(/^[，, ]+/,'')
 const q=reply.replace(/[\s，。！、,.!?？]/g,'').replace(/[零〇一二两三四五六七八九幺十\d]+(?=号?[栋楼幢]|室|式|市|事|点|时|月|号|日|$)/g,number)
 const fields={}
 if(!q||/^(不知道|不清楚|不确定|随便|确认|确认提交|提交|取消|不对|不要了|好的?|是的?|嗯|谢谢)$|怎么|如何|为什么|什么时间|哪些|几点|可以吗/.test(q))return {fields,skip:true}
 const named=clean.match(/(故障描述|办理事项|办理原因|物品|地点|特征说明|学号|姓名|所属学院)(?:改成|改为|换成|改到)/)?.[1]
 if(named&&options.fields[kind].includes(named))return {fields:{[named]:reply}}
 const missing=options.fields[kind].filter(k=>!previous[k])
 const focus=missing[0]
 const free=[]
 if(kind==='证件申办'){
  if(/校园卡挂失|挂失.*(?:校园卡|一卡通|饭卡)|(?:校园卡|一卡通|饭卡).*挂失/.test(q))fields.办理业务='校园卡挂失'
  else if(/乘车区间|优惠卡|改区间/.test(q))fields.办理业务='学生证乘车区间变更'
  else if(/学生证/.test(q))fields.办理业务='学生证补办'
  else if(/在读证明|在校证明|学籍证明/.test(q))fields.办理业务='在读证明开具'
  else if(/校园卡|一卡通|饭卡|补卡/.test(q))fields.办理业务='校园卡补办'
  const sno=reply.match(/\b(\d{8,14})\b/)
  if(sno)fields.学号=sno[1]
  if(/丢|遗失|损|坏|消磁|断|变更|出国|实习|签证|比赛|奖学金|证明|换|补|挂失/.test(q)&&!/^(?:我要|我想|帮我)?(?:办理|补办|挂失)?(?:校园卡|学生证|在读证明)(?:补办|挂失|开具)?$/.test(q)){
   fields.办理原因=reply
  }else if(focus==='办理原因'&&q.length>=2){
   fields.办理原因=reply
  }
  if(!fields.办理业务&&!fields.学号&&!fields.办理原因)free.push('办理原因')
 }else if(kind==='宿舍报修'){
  address(q,previous.宿舍位置,memo,fields)
  if(/^(?:房间号?是?)?\d+[式室号市事楼栋幢]*$/.test(q))return {fields,skip:true}
  const type=Object.entries({空调:/空调|制冷|制热/,家具:/床|桌|椅|柜|衣橱|书架|抽屉/,网络:/宽带|网络|断网|路由器/,水电:/水|灯|电|插座|马桶|花洒|龙头/,门窗:/门|窗|锁/}).find(([,re])=>re.test(q))
  if(type)fields.故障类型=type[0]
  else if(options.choices.故障类型.includes(q))fields.故障类型=q
  if(/坏|漏|断|堵|不|没|故障|破|异响|跳闸|松动|滴水|渗|响声|闪烁|脱落|缺失/.test(q))fields.故障描述=reply
  if(!/^(?:我想|我要|要|帮我|我想要|请帮我)?(?:申请)?(?:宿舍)?报修$/.test(q)&&(!('宿舍位置' in fields)||fields.故障描述)){
   if(!fields.故障类型||fields.故障描述||q.length>5&&!/报修|维修/.test(q))free.push('故障类型','故障描述')
  }
 }else if(kind==='失物招领'){
  if(/捡到|拾到|^招领$|捡的|捡了/.test(q))fields.登记类型='招领'
  else if(/丢|遗失|寻物|找不到|掉了/.test(q))fields.登记类型='寻物'
  const item=q.match(/校园卡|学生证|公交卡|身份证|钥匙串?|手机|钱包|水杯|保温杯|书包|背包|电脑|平板|蓝牙耳机|耳机|眼镜|雨伞|手表|书本|充电宝|笔袋|篮球|伞/)
  const site=q.match(/((?:[东西南北]区|第?[一二三四五六七八九0-9]{1,3}|[东西南北])?(?:图书馆|食堂|操场|体育馆|教学楼|宿舍楼|实验楼|校门|教室|服务大厅|超市|广场|餐厅|[0-9]+号楼|车站)(?:门口|附近|旁边|[一二三四五\d]楼)?)/)
  if(item)fields.物品=item[0]
  const landmark=points.filter(p=>p.name.length>=3&&q.includes(p.name))
    .sort((a,b)=>b.name.length-a.name.length)[0]
  if(landmark){
   const full=campuses[landmark.area].name+landmark.name
   const name=q.includes(full)?full:landmark.name
   const suffix=q.split(name)[1].match(/^(门口|附近|旁边|[一二三四五六七八九十0-9]+楼)?/)?.[0]
   fields.地点=name+suffix
  }else if(site)fields.地点=site[1]
  if(/色|图案|印有|上面|特征|品牌|刻着|贴纸|标记/.test(q))fields.特征说明=reply
  if(!/^(?:我要|我想|我|是)?(?:失物招领|寻物|招领|捡到的?|捡到了|拾到的?|丢了|丢的|捡的|捡了)$/.test(q)){
   if(!item&&(!site||fields.登记类型))free.push('物品')
   if(!fields.地点&&(!item||/在/.test(q)))free.push('地点')
   if(!fields.地点&&!item)free.push('特征说明')
  }
 }else if(kind==='窗口预约'){
  const win=options.windows.find(w=>q.toUpperCase().includes(w.split(' ')[0])||q.includes(w.slice(4)))
  if(win)fields.办理窗口=win
  appointment(q,options.today,previous.预约时间,memo,fields)
  if(/补办|挂失|打印|申请(?!预约)|缴费|开具|充值|办卡|办理(?!窗口|预约).+/.test(q))fields.办理事项=reply
  if(!win&&!('预约时间' in fields)&&!/预约|约个窗口/.test(q))free.push('办理事项')
 }
 for(const key of Object.keys(fields)){
  if(previous[key]&&!correction&&key!=='预约时间'&&key!=='宿舍位置')delete fields[key]
 }
 const need=free.filter(k=>!fields[k]&&!previous[k])
 return {fields,need,focus,reply}
}
