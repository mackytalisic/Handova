(function(){
var m=location.hash.match(/key=([A-Za-z0-9_-]{43})/),K=m&&m[1],C=65536,T=16,H=12;
function b64(s){s=s.replace(/-/g,'+').replace(/_/g,'/');var b=atob(s),u=new Uint8Array(b.length);for(var i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return u}
function cat(a,b){var o=new Uint8Array(a.length+b.length);o.set(a);o.set(b,a.length);return o}
var note=document.getElementById('e2e');
if(note)note.textContent=K?'End-to-end encrypted: files are decrypted in this page.':'This link is missing its #key=... part, so files cannot be decrypted. Open the full link.';
document.querySelectorAll('a[data-d]').forEach(function(a){a.addEventListener('click',function(ev){ev.preventDefault();dl(a).catch(function(e){alert('Download failed: '+(e&&e.message||e))})})});
document.querySelectorAll('a[data-dir]').forEach(function(a){a.href+=location.hash});
async function dl(a){
 if(!K){alert('Open the full link, including the #key=... part.');return}
 var key=await crypto.subtle.importKey('raw',b64(K),'AES-GCM',false,['decrypt']);
 var name=decodeURIComponent(a.getAttribute('data-d').split('/').pop());
 var w=null,parts=[];
 if(window.showSaveFilePicker){var fh=await showSaveFilePicker({suggestedName:name});w=await fh.createWritable()}
 var r=await fetch(a.getAttribute('data-d'),{credentials:'same-origin'});
 if(!r.ok)throw new Error('HTTP '+r.status);
 var hv=r.headers.get('X-Handova-Enc');
 if(!hv)throw new Error('the sender did not encrypt this file');
 var tm=hv.match(/size=(\d+)/),total=tm?+tm[1]:0,got=0,salt=null,idx=0,buf=new Uint8Array(0),sz=a.querySelector('.s');
 async function open(c,fin){var n=new Uint8Array(12);n.set(salt);new DataView(n.buffer).setUint32(8,idx++);
  var p=new Uint8Array(await crypto.subtle.decrypt({name:'AES-GCM',iv:n,additionalData:new Uint8Array([72,86,69,49,fin?1:0])},key,c));
  got+=p.length;if(w)await w.write(p);else parts.push(p);if(sz&&total)sz.textContent=Math.floor(got*100/total)+'%'}
 var rd=r.body.getReader();
 for(;;){var x=await rd.read();
  if(x.value){buf=cat(buf,x.value);
   if(!salt&&buf.length>=H){if(buf[0]!=72||buf[1]!=86||buf[2]!=69||buf[3]!=49)throw new Error('not an encrypted stream');salt=buf.slice(4,12);buf=buf.slice(H)}
   while(salt&&buf.length>C+T){await open(buf.slice(0,C+T),false);buf=buf.slice(C+T)}}
  if(x.done)break}
 if(!salt||buf.length<T)throw new Error('the download ended early');
 await open(buf,true);
 if(w)await w.close();else{var l=document.createElement('a');l.href=URL.createObjectURL(new Blob(parts));l.download=name;document.body.appendChild(l);l.click();setTimeout(function(){URL.revokeObjectURL(l.href);l.remove()},60000)}
 if(sz)sz.textContent='done'}
})();
