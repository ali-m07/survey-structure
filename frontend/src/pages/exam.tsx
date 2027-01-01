import {useState,useEffect,FormEvent} from "react";
import Head from "next/head";
import {apiClient,SURVEY_API} from "../services/api";
import {useLocale} from "../i18n/LocaleProvider";
import css from "../styles/Billing.module.css";

type Item = {id:number; question_text:string; options:string[]; points:string; correct?:number[]; explanation?:string; awarded?:string; note?:string};
type Attempt = {attempt_token:string; deadline_at:string; items:Item[]; status?:string};
type Result = {score_visible:boolean; score:string; max_score:string; items:Item[]; status:string};
type Certificate = {exam_title:string; candidate_name:string; score:string; revoked:boolean};
const base=SURVEY_API+"/exams/";
export default function Exam(){
 const {locale,direction}=useLocale();
 const t=(fa:string,en:string,fr:string)=>({fa,en,fr})[locale];
 const [survey,setSurvey]=useState("");
 const [attempt,setAttempt]=useState<Attempt>();
 const [result,setResult]=useState<Result>();
 const [cert,setCert]=useState<Certificate>();
 const [candidate,setCandidate]=useState(""); const [token,setToken]=useState("");
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState(false);
 const [now,setNow]=useState(Date.now);
 useEffect(()=>{
   const id=new URLSearchParams(location.search).get("survey");
   if(id && /^\d+$/.test(id))setSurvey(id);
   setToken(new URLSearchParams(location.hash.slice(1)).get("attempt")||"");
 },[]);
 useEffect(()=>{
   if(!attempt)return;
   const timer=setInterval(()=>setNow(Date.now()),1000);
   return ()=>clearInterval(timer);
 },[attempt]);
 const seconds=attempt?Math.max(0,Math.ceil((Date.parse(attempt.deadline_at)-now)/1000)):0;
 const action=async(e:FormEvent<HTMLFormElement>,mode:"start"|"resume"|"submit"|"verify")=>{
   e.preventDefault(); if(busy)return;
   const form=new FormData(e.currentTarget);
   const read=(key:string)=>String(form.get(key)||"").trim();
   const key=mode==="submit"?attempt!.attempt_token:token.trim();
   const url=base+"attempts/"+encodeURIComponent(key)+"/";
   setError(false);setBusy(true);
   try{
     if(mode==="verify"){
       setCert(undefined);
       setCert(await apiClient.request<Certificate>(base+"certificates/"+encodeURIComponent(read("code"))+"/","GET",undefined,true));
       return;
     }
     if(mode==="submit"){
       const answers=Object.fromEntries(attempt!.items.map(q=>[q.id,q.options.length?form.getAll(String(q.id)).map(Number):read(String(q.id))]));
       await apiClient.request(url+"submit/","POST",{answers,candidate_token:candidate.trim()||undefined},true);
       setAttempt(undefined);
     }else{
       const data=mode==="start"?
         await apiClient.request<Attempt>(base+"surveys/"+survey+"/attempts/start/","POST",{candidate_name:read("name"),candidate_token:candidate.trim()},true):
         await apiClient.request<Attempt>(url,"GET",undefined,true);
       if(mode==="start"||data.status==="in_progress"){
         const id=data.attempt_token||key;
         setToken(id);setAttempt({...data,attempt_token:id});setNow(Date.now());
         history.replaceState(null,"","#attempt="+encodeURIComponent(id));
         return;
       }
     }
     setResult(await apiClient.request<Result>(url+"result/","GET",undefined,true));
   }catch{setError(true)}finally{setBusy(false)}
 };
 const title=t("آزمون","Exam","Examen");
 return <main className={css.page} dir={direction} lang={locale}>
   <Head><title>{title}</title><meta name="referrer" content="no-referrer"/></Head>
   <h1>{title}</h1>
   {error&&<p role="alert">{t("درخواست ناموفق بود. کد و زمان آزمون را بررسی کنید.","Request failed. Check the code and exam time.","Échec. Vérifiez le code et l’horaire.")}</p>}
   {busy&&<progress/>}
   {attempt?<section>
     <header><strong role="timer">{Math.floor(seconds/60)}:{String(seconds%60).padStart(2,"0")}</strong>
       <button onClick={()=>navigator.clipboard.writeText(location.href).catch(()=>setError(true))}>{t("کپی لینک خصوصی نتیجه","Copy private result link","Copier le lien privé")}</button></header>
     <p>{t("پیش از خروج پاسخ‌ها را ارسال کنید. پیش‌نویس ذخیره نمی‌شود.","Submit before leaving. Drafts are not saved.","Envoyez avant de quitter. Aucun brouillon enregistré.")}</p>
     <form style={{gridTemplateColumns:"1fr"}} onSubmit={e=>action(e,"submit")}>
       {attempt.items.map(q=><fieldset key={q.id}><legend dir="auto">{q.question_text} ({q.points})</legend>
         {q.options.length?q.options.map((o,i)=><label style={{display:"flex",alignItems:"center"}} key={i}><input style={{width:"auto"}} type="checkbox" name={String(q.id)} value={i}/>{o}</label>):
         <textarea style={{width:"100%"}} rows={5} name={String(q.id)} aria-label={q.question_text}/>}
       </fieldset>)}
       <label>{t("کد دعوت در صورت نیاز","Invitation code if required","Code si nécessaire")}<input value={candidate} onChange={e=>setCandidate(e.target.value)}/></label><button disabled={busy||!seconds}>{seconds?t("ارسال پاسخ‌ها","Submit answers","Envoyer"):t("زمان تمام شد","Time expired","Temps écoulé")}</button>
     </form>
   </section>:<>
     {result&&<section>{result.score_visible?<><h2>{result.score} / {result.max_score}</h2>{result.items.map(q=><details key={q.id}><summary>{q.question_text} · {q.awarded} / {q.points}</summary>
       <p>{q.correct?.map(i=>q.options[i]).join(" · ")}</p><p>{q.explanation}</p><p>{q.note}</p></details>)}</>:t("نتیجه هنوز منتشر نشده است.","Results are pending.","Résultats en attente.")}</section>}
     {!token&&<section><h2>{t("شروع آزمون","Start exam","Commencer")}</h2>
       <form onSubmit={e=>action(e,"start")}>
         <label>{t("شناسه آزمون","Exam ID","Numéro")}<input required pattern="[0-9]+" value={survey} onChange={e=>setSurvey(e.target.value)}/></label>
         <label>{t("نام","Name","Nom")}<input name="name" maxLength={120}/></label>
         <label>{t("کد داوطلب یا دعوت","Candidate or invitation code","Code candidat ou invitation")}<input name="candidate" value={candidate} onChange={e=>setCandidate(e.target.value)} required maxLength={120}/></label>
         <button disabled={busy}>{t("شروع","Start","Démarrer")}</button>
       </form>
     </section>}
     <section><form onSubmit={e=>action(e,"resume")}>
       <label>{t("کد خصوصی آزمون","Private attempt code","Code privé")}<input value={token} required pattern="[A-Za-z0-9_\-]+" onChange={e=>{setResult(undefined);setToken(e.target.value)}}/></label>
       <button disabled={busy}>{t("ادامه یا مشاهده نتیجه","Resume or view result","Reprendre ou consulter")}</button>
     </form></section>
     <details><summary>{t("استعلام گواهی","Verify certificate","Vérifier un certificat")}</summary>
       <form onSubmit={e=>action(e,"verify")}><input name="code" aria-label={t("کد گواهی","Certificate code","Code du certificat")} required onChange={()=>setCert(undefined)}/><button disabled={busy}>{t("بررسی","Verify","Vérifier")}</button></form>
       {cert&&<p>{cert.exam_title} · {cert.candidate_name} · {cert.score} · {cert.revoked?t("باطل","Revoked","Révoqué"):t("معتبر","Valid","Valide")}</p>}
     </details>
   </>}
 </main>;
}

