const cfg = window.TAHA_CONFIG;
const headers = {"Content-Type":"application/json","X-CSRF-Token":cfg.csrf};
const appRoot = document.querySelector(".app");
const listEl = document.getElementById("conversationList");
const messagesEl = document.getElementById("messagesArea");
const welcome = document.getElementById("welcome");
const chatView = document.getElementById("chatView");
const modal = document.getElementById("modalBackdrop");
let conversations = [];
let activeId = null;
let activeTitle = "";
let socket = null;
let typingTimer = null;
let lastNotificationAt = 0;

function toast(text){const el=document.getElementById("toast");el.textContent=text;el.classList.add("show");setTimeout(()=>el.classList.remove("show"),2300)}
function faNum(n){return String(n).replace(/\d/g,d=>"۰۱۲۳۴۵۶۷۸۹"[d])}
function timeText(value){if(!value)return "";try{return new Date(value).toLocaleTimeString("fa-IR",{hour:"2-digit",minute:"2-digit"})}catch{return ""}}
async function api(url, options={}) {
  const res=await fetch(url,options);
  let data={};try{data=await res.json()}catch{}
  if(!res.ok)throw new Error(data.error||"خطایی رخ داد");
  return data;
}
function initSocket(){
  if(typeof io!=="function"){document.getElementById("connectionState").textContent="حالت دریافت دوره‌ای";return}
  socket=io();
  socket.on("connect",()=>{document.getElementById("connectionState").textContent="اتصال زنده برقرار است";if(activeId)socket.emit("join_conversation",{conversation_id:activeId})});
  socket.on("disconnect",()=>document.getElementById("connectionState").textContent="اتصال قطع شد؛ تلاش دوباره...");
  socket.on("new_message",msg=>{
    // The server broadcasts one event to the room; determine ownership per receiving browser.
    msg.mine = msg.sender === cfg.username;
    if(msg.conversation_id===activeId){appendMessage(msg);markRead(activeId)}
    loadConversations();
    if(!msg.mine && document.hidden && Date.now()-lastNotificationAt>1200){lastNotificationAt=Date.now();notifyMessage(msg)}
  });
  socket.on("message_updated",data=>{const body=document.querySelector(`[data-message-id="${data.id}"] .message-body`);if(body)body.textContent=data.message+" (ویرایش‌شده)"});
  socket.on("message_deleted",data=>{const el=document.querySelector(`[data-message-id="${data.id}"] .message-body`);if(el)el.textContent="این پیام حذف شده است."});
  socket.on("user_typing",data=>{if(data.conversation_id===activeId){const line=document.getElementById("typingLine");line.textContent=data.username+" در حال نوشتن است...";clearTimeout(typingTimer);typingTimer=setTimeout(()=>line.textContent="",1800)}});
}
async function loadConversations(){
  try{
    conversations=await api("/api/conversations");
    const q=document.getElementById("chatSearch").value.trim().toLowerCase();
    const filtered=conversations.filter(c=>c.title.toLowerCase().includes(q));
    listEl.replaceChildren();
    document.getElementById("chatCount").textContent=faNum(conversations.length);
    if(!filtered.length){const empty=document.createElement("div");empty.className="loading";empty.textContent=q?"گفت‌وگویی پیدا نشد.":"هنوز گفت‌وگویی نداری؛ روی + بزن.";listEl.append(empty);return}
    filtered.forEach(c=>{
      const item=document.createElement("div");item.className="conversation-item"+(c.id===activeId?" active":"");
      const avatar=document.createElement("div");avatar.className="conv-avatar";avatar.textContent=c.kind==="group"?"G":c.title.slice(0,1).toUpperCase();
      const info=document.createElement("div");info.className="conv-info";
      const top=document.createElement("div");top.className="conv-top";
      const title=document.createElement("b");title.textContent=c.title;
      const time=document.createElement("time");time.textContent=timeText(c.last_time);
      top.append(title,time);
      const preview=document.createElement("div");preview.className="conv-preview";preview.textContent=c.last_message;
      info.append(top,preview);item.append(avatar,info);
      if(c.unread>0){const badge=document.createElement("span");badge.className="unread";badge.textContent=faNum(c.unread);item.append(badge)}
      item.addEventListener("click",()=>openConversation(c.id));listEl.append(item);
    });
  }catch(e){listEl.textContent=e.message}
}
async function openConversation(id){
  const c=conversations.find(x=>x.id===id);if(!c)return;
  activeId=id;activeTitle=c.title;
  document.getElementById("chatTitle").textContent=c.title;
  document.getElementById("chatAvatar").textContent=c.kind==="group"?"G":c.title.slice(0,1).toUpperCase();
  document.getElementById("chatSubtitle").textContent=c.kind==="group"?"گروه":"گفت‌وگوی خصوصی";
  welcome.hidden=true;chatView.hidden=false;appRoot.classList.add("chat-open");
  messagesEl.replaceChildren();
  const divider=document.createElement("div");divider.className="date-divider";const span=document.createElement("span");span.textContent="پیام‌ها";divider.append(span);messagesEl.append(divider);
  try{
    const msgs=await api(`/api/conversations/${id}/messages`);
    msgs.forEach(appendMessage);messagesEl.scrollTop=messagesEl.scrollHeight;
    await markRead(id);
    if(socket)socket.emit("join_conversation",{conversation_id:id});
    loadConversations();
  }catch(e){toast(e.message)}
}
function appendMessage(m){
  if(document.querySelector(`[data-message-id="${m.id}"]`))return;
  const wrap=document.createElement("article");wrap.className="message"+(m.mine?" mine":"");wrap.dataset.messageId=m.id;
  const head=document.createElement("div");head.className="message-head";
  const sender=document.createElement("b");sender.textContent=m.mine?"شما":m.sender;
  const time=document.createElement("time");time.textContent=timeText(m.created_at);
  head.append(sender,time);wrap.append(head);
  const body=document.createElement("p");body.className="message-body";body.textContent=m.message+(m.edited?" (ویرایش‌شده)":"");wrap.append(body);
  if(m.file_url&&!m.deleted){const a=document.createElement("a");a.className="file-link";a.href=m.file_url;a.target="_blank";a.rel="noopener";a.textContent="📎 "+m.file_name;wrap.append(a)}
  if(m.mine&&!m.deleted){
    const actions=document.createElement("div");actions.className="message-actions";
    if(!m.file_url){const edit=document.createElement("button");edit.textContent="ویرایش";edit.onclick=()=>editMessage(m.id,m.message);actions.append(edit)}
    const del=document.createElement("button");del.textContent="حذف";del.onclick=()=>deleteMessage(m.id);actions.append(del);wrap.append(actions);
  }
  messagesEl.append(wrap);messagesEl.scrollTop=messagesEl.scrollHeight;
}
async function markRead(id){try{await api(`/api/conversations/${id}/read`,{method:"POST",headers:{"X-CSRF-Token":cfg.csrf}})}catch{}}
async function sendMessage(event){
  event.preventDefault();if(!activeId)return;
  const input=document.getElementById("messageInput");const file=document.getElementById("fileInput").files[0];const message=input.value.trim();
  if(!message&&!file)return;
  const form=new FormData();form.append("message",message);if(file)form.append("file",file);
  try{
    const msg=await api(`/api/conversations/${activeId}/messages`,{method:"POST",headers:{"X-CSRF-Token":cfg.csrf},body:form});
    appendMessage(msg);input.value="";document.getElementById("fileInput").value="";input.style.height="auto";loadConversations();
  }catch(e){toast(e.message)}
}
async function editMessage(id,oldText){
  const next=prompt("متن جدید پیام:",oldText);if(next===null||!next.trim())return;
  try{await api(`/api/messages/${id}`,{method:"PUT",headers,body:JSON.stringify({message:next.trim()})});const body=document.querySelector(`[data-message-id="${id}"] .message-body`);if(body)body.textContent=next.trim()+" (ویرایش‌شده)";}catch(e){toast(e.message)}
}
async function deleteMessage(id){
  if(!confirm("پیام حذف شود؟"))return;
  try{await api(`/api/messages/${id}`,{method:"DELETE",headers:{"X-CSRF-Token":cfg.csrf}});const body=document.querySelector(`[data-message-id="${id}"] .message-body`);if(body)body.textContent="این پیام حذف شده است.";loadConversations()}catch(e){toast(e.message)}
}
function openModal(){modal.hidden=false;document.getElementById("modalError").textContent="";document.getElementById("targetUsername").focus()}
function closeModal(){modal.hidden=true}
async function createDirect(){
  const username=document.getElementById("targetUsername").value.trim();
  try{const data=await api("/api/conversations",{method:"POST",headers,body:JSON.stringify({kind:"direct",username})});closeModal();await loadConversations();const c=conversations.find(x=>x.id===data.id);if(c)openConversation(c.id)}catch(e){document.getElementById("modalError").textContent=e.message}
}
async function createGroup(){
  const title=document.getElementById("groupTitle").value.trim();
  const members=document.getElementById("groupMembers").value.split(",").map(x=>x.trim()).filter(Boolean);
  try{const data=await api("/api/conversations",{method:"POST",headers,body:JSON.stringify({kind:"group",title,members})});closeModal();await loadConversations();const c=conversations.find(x=>x.id===data.id);if(c)openConversation(c.id)}catch(e){document.getElementById("modalError").textContent=e.message}
}
let userSearchTimer;
document.getElementById("targetUsername").addEventListener("input",e=>{
  clearTimeout(userSearchTimer);const q=e.target.value.trim();const box=document.getElementById("userSuggestions");box.replaceChildren();if(q.length<2)return;
  userSearchTimer=setTimeout(async()=>{try{const users=await api(`/api/users?q=${encodeURIComponent(q)}`);users.forEach(u=>{const row=document.createElement("div");row.className="suggestion";row.textContent=u.username;row.onclick=()=>{document.getElementById("targetUsername").value=u.username;box.replaceChildren()};box.append(row)})}catch{}},250);
});
document.getElementById("newChatBtn").onclick=openModal;
document.getElementById("welcomeNew").onclick=openModal;
document.getElementById("closeModal").onclick=closeModal;
modal.addEventListener("click",e=>{if(e.target===modal)closeModal()});
document.getElementById("createDirect").onclick=createDirect;
document.getElementById("createGroup").onclick=createGroup;
document.querySelectorAll(".tab").forEach(tab=>tab.onclick=()=>{
  document.querySelectorAll(".tab").forEach(t=>t.classList.toggle("active",t===tab));
  document.getElementById("directPane").hidden=tab.dataset.tab!=="direct";
  document.getElementById("groupPane").hidden=tab.dataset.tab!=="group";
});
document.getElementById("messageForm").addEventListener("submit",sendMessage);
document.getElementById("messageInput").addEventListener("keydown",e=>{
  if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();document.getElementById("messageForm").requestSubmit()}
  if(socket&&activeId&&e.key!=="Enter")socket.emit("typing",{conversation_id:activeId});
});
document.getElementById("messageInput").addEventListener("input",e=>{e.target.style.height="auto";e.target.style.height=Math.min(e.target.scrollHeight,110)+"px"});
document.getElementById("chatSearch").addEventListener("input",loadConversations);
document.getElementById("refreshBtn").onclick=()=>{if(activeId)openConversation(activeId);loadConversations()};
document.getElementById("backBtn").onclick=()=>appRoot.classList.remove("chat-open");
document.getElementById("notifyBtn").onclick=async()=>{
  if(!("Notification"in window)){toast("مرورگر اعلان را پشتیبانی نمی‌کند.");return}
  const permission=await Notification.requestPermission();toast(permission==="granted"?"اعلان‌ها فعال شدند.":"اجازه اعلان داده نشد.");
};
function notifyMessage(msg){if("Notification"in window&&Notification.permission==="granted"){new Notification("پیام جدید از "+msg.sender,{body:msg.message,icon:""})}}
async function heartbeat(){try{await api("/api/heartbeat",{method:"POST",headers:{"X-CSRF-Token":cfg.csrf}})}catch{}}
initSocket();loadConversations();heartbeat();setInterval(heartbeat,45000);setInterval(()=>{if(activeId&&!socket?.connected)openConversation(activeId)},5000);setInterval(loadConversations,12000);
