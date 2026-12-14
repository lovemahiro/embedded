const clean = s => s.toLowerCase().replace(/[\s，。？！、,.!?“”]/g,'')
export function resolve(data, raw, last) {
  const q=clean(raw).replace(/成绩但/g,'成绩单').replace(/打应/g,'打印').replace(/学生(怎么|如何|要)?补办/g,'学生证补办').replace(/校圆卡/g,'校园卡')
  const {places,faq}=data
  if(!q) return {}
  const direct=faq.find(f=>clean(f.title)===q)
  if(direct) return {f:direct,id:direct.place}
  if(/^(南入口|南门|难入口|入口|大门)(在哪(里|儿)?|怎么走|的位置)?$/.test(q))return {entry:true}
  if(/^(大厅|服务大厅|校园服务大厅)?(有哪(些|几个)|都有什么|有啥|有哪些|有什么)(服务|窗口|业务|部门|功能|事项)/.test(q))return {help:true}
  const hours=/几点|星期|周末|开放|开门|营业|下班|上班|关门|中午|办公时间|休息|工作时间|服务时间|上班时间|周[六日天]|全天|礼拜/.test(q)
  const route=/怎么走|在哪|在哪儿|哪里|哪边|带我|去往|路线|怎么去|位置|导航|找一下|到哪|几号|哪个窗口|带路|我想去|往哪/.test(q)
  const more=/材料|带什么|带啥|证件|怎么办|怎么弄|流程|需要什么|准备什么|要什么|怎么申请/.test(q)
  const score = terms => Math.max(0,...terms.map(t=>q.includes(clean(t))?clean(t).length:0))
  const ranked=places.map(p=>[p,Math.max(q.includes(p.id.toLowerCase())?12:0,score([p.name,...p.aliases]))]).sort((a,b)=>b[1]-a[1])
  let [p,points]=ranked[0]
  if(!points)p=null
  const extra=faq.filter(x=>x.aliases).map(x=>[x,score(x.aliases)]).sort((a,b)=>b[1]-a[1])[0]
  if(extra?.[1] && (!points || p.id===extra[0].place || extra[1]>points || /密码重置/.test(q)))p=places.find(x=>x.id===extra[0].place)
  if(/图书馆|宿舍楼|教学楼|食堂|体育馆|校医院|厕所|卫生间|洗手间|医务室|餐厅/.test(q)&&!hours&&!/服务|窗口|打印|续借|借书|办理|咨询|还书/.test(q))return {outside:true}
  if(/多少钱|收费|费用多少|价格|几天|多久|电话|联系方式|收费标准|截止|负责人|多少元|免费|几楼|楼层|代办|注销|退款|赔偿|扣费|天气|营业额|校车|公交|怎么坐车|今天几号/.test(q))return {blocked:true}
  if(/怎么走|怎么去|路线|导航/.test(q)&&p&&!more)return {id:p.id,route:true,f:extra?.[1]&&extra[0].place===p.id?extra[0]:faq.find(x=>x.place===p.id)}
  if(hours && (p || /大厅|周末|上班|下班|开门|营业|办公|服务时间|关门|几点开放|周[六天日]/.test(q)||last)){
    if(/图书馆|食堂|医院|商店|体育馆|超市|浴室/.test(q))return {}
    return {f:faq[19],id:p?.id||last?.id||'C07',hours:true}
  }
  const rest=q.replace(/请问|这个|具体|需要|什么样的|什么|哪些|这里|那里|怎么走|怎么去|怎么办|材料|路线|位置|流程|怎么申请|在哪里|在哪|哪里|哪儿|证件|一下|准备|东西|如何|哪个窗口|[那还都要我去想请它在能需带办用些的吗呢啥找]/g,'')
  if(!p && last?.id && !rest && (route||more)){
    const f=last.hours?faq.find(x=>x.place===last.id):last.f
    return {id:last.id,f,route,more,followup:true}
  }
  if(!p){
    if(/数数服务|图书服|图书福/.test(q))return {options:['C03','C06','C07']}
    if(/^(你好|您好|小橙|hi|hello|你是谁|你能做什么|帮助|谢谢|再见|早上好|下午好)$/.test(q))return {hello:true}
    if(/补办|补卡|丢了|挂失/.test(q))return {options:['B01','B04','C05']}
    return {}
  }
  if(points && ranked[1][1]===points && p.id===ranked[0][0].id && !extra?.[1])return {options:ranked.filter(t=>t[1]===points).map(t=>t[0].id)}
  const f=extra?.[1] && extra[0].place===p.id ? extra[0] : faq.find(x=>x.place===p.id)
  if(p.id==='C07'&&!hours)return {id:p.id,route:true}
  if((q===p.id.toLowerCase()||q===p.name||q.endsWith('窗口'))&&!more)return {id:p.id,route:true,f}
  if(/丢|遗失|补办/.test(q)&&p.id==='B01'&&!/解挂|找到了/.test(q))return {id:p.id,f:faq[6],more}
  return {id:p.id,f,more,route:route&&!more&&!/补办|挂失|充值|打印成绩|丢了|怎么|申请|缴纳|交学费|登记/.test(q.replace(/怎么走|怎么去/g,''))}
}

// Window coordinates and route geometry share a single definition.
// The middle aisle runs north from the south entry. Each counter faces south.
export function geometry(id){
  const zone=id[0], n=Number(id.slice(1))-1
  const row=zone==='A'?0:1+Math.floor(n/3)
  const x=row===0?100+120*n:(row===3?(zone==='B'?100:700):(zone==='B'?100:460)+120*(n%3))
  const y=[87,226,348,470][row]
  const lane=[157,288,410,531][row]
  const end=y+46
  const segment=[[400,531],[400,lane],[x,lane],[x,end]].filter((p,i,a)=>!i||p[1]!==a[i-1][1]||p[0]!==a[i-1][0])
  const dir=x<400?'左':'右'
  const where=['最里面的横向通道','第二条横向通道','第一条横向通道','入口处'][row]
  const walk=row===3?'在南入口':('从南入口沿中间过道直行到'+where)
  const instruction=walk+'，向'+dir+'转，'+id+' 在通道北侧。'
  return {x,y,row,segment,instruction,dir}
}
