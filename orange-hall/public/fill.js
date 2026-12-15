// Keep form data on the device until the visitor explicitly submits.
export function intent(text){
 if(/怎么|如何|在哪|哪里|材料|能不能|可以吗|几点开放|路线|去哪个/.test(text))return
 if(/查.{0,6}(进度|工单|申请|预约)/.test(text))return '进度查询'
 if(/报修|宿舍.*(坏了|漏水|不制冷|断电)|空调.*(坏了|不制冷)/.test(text))return '宿舍报修'
 if(/捡到|拾到|寻物|失物招领|弄丢|(?:手机|耳机|钱包|雨伞|钥匙|书包)丢了|丢了.+(包|伞|钥匙|耳机|手机|卡)|寻找失物/.test(text))return '失物招领'
 if(/预约/.test(text)&&!/心理|简历/.test(text))return '窗口预约'
}

function number(value){
 const digits=s=>s.replace(/[零〇一二两三四五六七八九幺]/g,c=>'0012234567891'['零〇一二两三四五六七八九幺'.indexOf(c)])
 const [t,u]=digits(value).split('十')
 return u===undefined?t:String(Number(t||1)*10+Number(u||0))
}

export function extract(kind,text,options,previous){
 const q=text.replace(/[\s，。！、,!?？]/g,'').replace(/[零〇一二两三四五六七八九幺十\d]+(?=号?[栋楼幢]|室|点|时|$)/g,number)
 const fields={}
 if(kind==='宿舍报修'){
  const room=q.match(/([东西南北]区)?(\d{1,3})号?[栋楼幢](?:宿舍楼?|的|房间)?([零〇一二两三四五六七八九幺\d]{3,5})/)
  if(room)fields.宿舍位置=(room[1]||'')+room[2]+'号楼'+number(room[3])+'室'
  const type=Object.entries({空调:/空调|制冷|制热/,水电:/水|灯|电|插座|马桶/,门窗:/门|窗|锁/,家具:/床|桌|椅|柜/,网络:/宽带|网络|断网/}).find(([,re])=>re.test(q))
  if(type)fields.故障类型=type[0]
  else if(options.choices.故障类型.includes(q))fields.故障类型=q
  if(/坏|漏|断|堵|不|没|故障|破|异响|跳闸|松动/.test(q))fields.故障描述=text
 }else if(kind==='失物招领'){
  if(/捡到|拾到|招领/.test(q))fields.登记类型='招领'
  else if(/丢|遗失|寻物|找不到|掉了/.test(q))fields.登记类型='寻物'
  const item=q.match(/校园卡|学生证|公交卡|身份证|钥匙串?|手机|钱包|水杯|保温杯|书包|背包|电脑|平板|蓝牙耳机|耳机|眼镜|雨伞|手表|书本|充电宝|笔袋|篮球|伞/)
  const site=q.match(/((?:[东西南北]区|第?[一二三四五六七八九0-9]{1,3}|[东西南北])?(?:图书馆|食堂|操场|体育馆|教学楼|宿舍楼|实验楼|校门|教室|服务大厅|超市|广场|餐厅|[0-9]+号楼|车站)(?:门口|附近|旁边|[一二三四五\d]楼)?)/)
  if(item)fields.物品=item[0]
  if(site)fields.地点=site[1]
  if(/色|图案|印有|上面|特征|品牌|刻着|贴纸|标记/.test(q))fields.特征说明=text
 }else if(kind==='窗口预约'){
  const win=options.windows.find(w=>q.toUpperCase().includes(w.split(' ')[0])||q.includes(w.slice(4)))
  if(win)fields.办理窗口=win
  const day=q.match(/今天|明天|后天/)?.[0]
  const hour=q.match(/(\d{1,2})(?:点|时|:00)/)
  if(day||hour){
   const date=day?new Date(Date.parse(options.today)+['今天','明天','后天'].indexOf(day)*86400000).toISOString().slice(0,10):previous.预约时间?.slice(0,10)
   let h=Number(hour?.[1])
   if(h<8&&/下午/.test(q))h+=12
   const time=hour?String(h).padStart(2,'0')+':00':previous.预约时间?.slice(-5)
   if(date&&time&&!/半|点[一二三四五六七八九\d]/.test(q))fields.预约时间=date+' '+time
   else fields.预约时间=''
  }
  if(win||/办理|补办|挂失|打印|申请|咨询|缴费|开具/.test(q))fields.办理事项=text
 }
 return fields
}
