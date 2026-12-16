const $=selector=>document.querySelector(selector)
const USERNAME=/^[A-Za-z0-9_\u4e00-\u9fff]{2,24}$/

function show(tab){
 const login=tab==='login'
 $('#tab-login').setAttribute('aria-selected',String(login))
 $('#tab-register').setAttribute('aria-selected',String(!login))
 $('#form-login').hidden=!login
 $('#form-register').hidden=login
 const target=login?$('#login-user'):$('#reg-user')
 setTimeout(()=>target.focus(),30)
}

function clearMessages(){
 for(const id of ['login-msg','reg-msg','reg-ok'])$('#'+id).textContent=''
}

async function post(path,payload){
 const response=await fetch(path,{
  method:'POST',
  headers:{'Content-Type':'application/json','Accept':'application/json'},
  body:JSON.stringify(payload)
 })
 let data={}
 try{data=await response.json()}catch{}
 return {ok:response.ok,status:response.status,data}
}

function explain(error,fallback){
 return typeof error==='string'&&error?error:fallback
}

async function login(){
 const button=$('#login-go'),message=$('#login-msg')
 const username=$('#login-user').value.trim(),password=$('#login-pass').value
 clearMessages()
 if(!username||!password){message.textContent='请输入用户名和密码。';return}
 button.disabled=true
 try{
  const result=await post('/auth/login',{username,password})
  if(result.ok){location.href=result.data.redirect||'/admin.html';return}
  message.textContent=explain(result.data.error,'登录失败，请稍后重试。')
 }catch{
  message.textContent='无法连接服务，请稍后重试。'
 }finally{
  button.disabled=false
 }
}

async function register(){
 const button=$('#reg-go'),message=$('#reg-msg'),success=$('#reg-ok')
 const username=$('#reg-user').value.trim(),password=$('#reg-pass').value,confirm=$('#reg-pass2').value
 clearMessages()
 if(!USERNAME.test(username)){message.textContent='用户名需为 2–24 位中文、字母、数字或下划线。';return}
 if(password.length<8){message.textContent='密码至少 8 位。';return}
 if(password!==confirm){message.textContent='两次输入的密码不一致。';return}
 button.disabled=true
 try{
  const result=await post('/auth/register',{username,password})
  if(result.ok){
   if(result.data.redirect){location.href=result.data.redirect;return}
   $('#reg-user').value=$('#reg-pass').value=$('#reg-pass2').value=''
   success.textContent='注册成功，请等待管理员在后台「成员管理」中审核通过后登录。'
   return
  }
  message.textContent=explain(result.data.error,'注册失败，请稍后重试。')
 }catch{
  message.textContent='无法连接服务，请稍后重试。'
 }finally{
  button.disabled=false
 }
}

function bindEnter(input,action){
 input.addEventListener('keydown',event=>{
  if(event.key==='Enter'){event.preventDefault();action()}
 })
}

async function init(){
 $('#tab-login').onclick=()=>{clearMessages();show('login')}
 $('#tab-register').onclick=()=>{clearMessages();show('register')}
 $('#login-go').onclick=login
 $('#reg-go').onclick=register
 bindEnter($('#login-user'),login)
 bindEnter($('#login-pass'),login)
 bindEnter($('#reg-user'),register)
 bindEnter($('#reg-pass'),register)
 bindEnter($('#reg-pass2'),register)
 try{
  const response=await fetch('/auth/me',{cache:'no-store'})
  const me=await response.json()
  if(me.user){location.href='/admin.html';return}
  if(me.needs_setup){
   $('#auth-sub').textContent='首次使用：还没有任何账号，请先注册管理员账号。'
   $('#reg-note').textContent='当前系统还没有账号，你注册的第一个账号将自动成为管理员并立即登录；之后的账号需管理员审核。'
   show('register')
  }
 }catch{}
}

init()
