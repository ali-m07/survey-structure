import SurveyTabs from "../components/SurveyTabs";
import {useRouter} from "next/router";
import Head from "next/head";
import Link from "next/link";
import {useEffect,useState,FormEvent} from "react";
import {apiClient,SURVEY_API} from "../services/api";
import {useLocale} from "../i18n/LocaleProvider";
import {useAuth} from "../hooks/useAuth";
import css from "../styles/Billing.module.css";

const base=SURVEY_API+"/exams/";
type Survey={id:number;title:string;can_edit?:boolean};
type Config={configured:boolean;time_limit_minutes:number;max_attempts:number;draw_count:number;pass_score:string;released_at:string;scoring:string;updated_at:string};
type Item={id:number;topic:string;question_text:string;difficulty:number;points:string;options:string[];correct:number[];explanation:string};
type Entry={id:number;candidate_name:string;status:string;score:string;max_score:string;raw_answers:Record<number,string|number[]>;display_order:number[];grading:Record<number,{points:string;note:string}>};
type Page<T>={results:T[];count:number};
function useText(){
 const {locale}=useLocale();
 return (fa:string,en:string,fr:string)=>({fa,en,fr})[locale];
}
export default function Exams(){
 const {locale,direction}=useLocale();
 const {tenant,authenticated,canEdit}=useAuth();
 const t=useText();
 const [surveys,setSurveys]=useState<Survey[]>([]);
 const router=useRouter();
 const selected = typeof router.query.survey === "string" ? router.query.survey : "";
 const id = surveys.some(survey => String(survey.id) === selected) ? selected : "";
 const [failed,setFailed]=useState(false);
 useEffect(()=>{
   let active=true;
   setSurveys([]);setFailed(false);
   if(tenant&&authenticated)apiClient.get<Survey[]|Page<Survey>>(SURVEY_API+"/surveys/",{"X-Tenant-ID":tenant})
     .then(data=>{if(active)setSurveys(Array.isArray(data)?data:data.results)})
     .catch(()=>{if(active)setFailed(true)});
   return ()=>{active=false};
 },[tenant,authenticated]);
 const title=t("مدیریت آزمون‌ها","Manage exams","Gestion des examens");
 return <main className={css.page} dir={direction} lang={locale}>
   <Head><title>{title}</title></Head>
   {id ? <SurveyTabs id={id} current="exam" canEdit={canEdit && surveys.find(s => String(s.id) === id)?.can_edit !== false}/> :
    <Link href="/workspace">{t("فضای کاری","Workspace","Espace de travail")}</Link>}
   <h1>{title}</h1>
   {failed&&<p role="alert">{t("بارگذاری ناموفق بود","Unable to load surveys","Chargement impossible")}</p>}
   <label>{t("پرسشنامه","Survey","Questionnaire")}<select value={id} onChange={e=>void router.replace({pathname:"/exams",query:e.target.value ? {survey:e.target.value} : {}},undefined,{shallow:true})}>
     <option value="">{t("انتخاب کنید","Select a survey","Sélectionner")}</option>
     {surveys.map(s=><option key={s.id} value={s.id}>{s.title}</option>)}
   </select></label>
   {selected && surveys.length > 0 && !id && <p role="alert">{t("پرسشنامه در دسترس نیست","Survey unavailable","Questionnaire indisponible")}</p>}
   {id&&tenant&&authenticated&&<Desk key={tenant+":"+id} id={id} tenant={tenant}/>}
 </main>
}
function Desk({id,tenant}:{id:string;tenant:string}){
 const t=useText();
 const url=base+"surveys/"+id+"/";
 const [config,setConfig]=useState<Config>();
 const [items,setItems]=useState<Item[]>([]);
 const [attempts,setAttempts]=useState<Page<Entry>>();
 const [page,setPage]=useState(1);
 const [revision,setRevision]=useState(0);
 const [busy,setBusy]=useState(true);
 const [failed,setFailed]=useState(false);
 const [notice,setNotice]=useState("");
 useEffect(()=>{
   let active=true;
   const headers={"X-Tenant-ID":tenant};
   async function load(){
     const settings=await apiClient.get<Config>(url+"config/",headers);
     if(!active)return;
     setConfig(settings);
     if(!settings.configured)return;
     const bank:Item[]=[];
     for(let p=1;active;p++){
       const data=await apiClient.get<Page<Item>>(url+"items/?page="+p,headers);
       bank.push(...data.results);
       if(!data.results.length||bank.length>=data.count)break;
     }
     if(!active)return;
     setItems(bank);
     const entries=await apiClient.get<Page<Entry>>(url+"attempts/?page="+page,headers);
     if(active)setAttempts(entries);
   }
   setBusy(true);setFailed(false);setAttempts(undefined);
   load().catch(()=>{if(active)setFailed(true)}).finally(()=>{if(active)setBusy(false)});
   return ()=>{active=false};
 },[url,tenant,revision,page]);
 async function save(path:string,data:unknown,method="POST"){
   if(busy)return;
   setBusy(true);setFailed(false);setNotice("");
   try{
     const response=await apiClient.request<{code?:string}>(path,method,data,false,{"X-Tenant-ID":tenant});
     setNotice(response.code||t("ثبت شد","Saved","Enregistré"));setRevision(r=>r+1);
   }catch{setFailed(true);setBusy(false)}
 }
 const submit=t("ذخیره","Save","Enregistrer");
 const points=t("نمره","Points","Points");
 const reason=t("دلیل","Reason","Motif");
 function itemForm(item?:Item){
   function write(e:FormEvent<HTMLFormElement>){
     e.preventDefault();
     const fields=new FormData(e.currentTarget);
     const lines=String(fields.get("options")).split("\n").map(o=>o.trim()).filter(Boolean);
     const data={...Object.fromEntries(fields),difficulty:Number(fields.get("difficulty")),options:lines.map(o=>o.replace(/^\*\s*/,"")),correct:lines.flatMap((o,i)=>o.startsWith("*")?[i]:[])};
     if(item)void save(base+"items/"+item.id+"/",data,"PATCH");
     else void save(url+"items/",{items:[data]});
   }
   return <details key={(item?.id||0)+"-"+revision}>
     <summary>{item?.question_text||t("افزودن سؤال","Add question","Ajouter une question")}</summary>
     <form onSubmit={write}>
       <label>{t("موضوع","Topic","Thème")}<input name="topic" required defaultValue={item?.topic}/></label>
       <label>{t("سختی","Difficulty","Difficulté")}<input name="difficulty" type="number" required min={1} max={5} defaultValue={item?.difficulty||1}/></label>
       <label>{points}<input name="points" type="number" min=".01" max="999.99" step=".01" required defaultValue={item?.points||1}/></label>
       <label>{t("سؤال","Question","Question")}<textarea name="question_text" required defaultValue={item?.question_text}/></label>
       <label>{t("هر گزینه در یک خط، قبل از پاسخ درست * بگذارید. برای تشریحی خالی بگذارید.","One option per line. Prefix correct choices with *. Leave blank for an essay.","Une option par ligne. Marquez les bonnes réponses avec *. Vide pour une rédaction.")}<textarea name="options" rows={4} defaultValue={item?.options.map((o,i)=>(item.correct.includes(i)?"* ":"")+o).join("\n")}/></label>
       <label>{t("توضیح پاسخ","Explanation","Explication")}<textarea name="explanation" defaultValue={item?.explanation}/></label>
       <button disabled={busy}>{submit}</button>
     </form>
   </details>
 }
 return <>
   {busy&&<progress/>}
   {failed&&<p role="alert">{t("درخواست ناموفق بود. مقادیر و دسترسی را بررسی کنید.","Request failed. Check permissions and values.","Échec. Vérifiez les valeurs et les droits.")}</p>}
   {notice&&<p role="status"><bdi>{notice}</bdi></p>}
   {config&&<section><h2>{t("تنظیمات آزمون","Exam settings","Paramètres")}</h2>
     <form key={config.updated_at} onSubmit={e=>{
       e.preventDefault();const fields=Object.fromEntries(new FormData(e.currentTarget));
       void save(url+"config/",{...fields,pass_score:fields.pass_score||null},"PUT");
     }}>
       <label>{t("زمان به دقیقه","Minutes","Minutes")}<input type="number" name="time_limit_minutes" min={1} max={600} defaultValue={config.time_limit_minutes||30} required/></label>
       <label>{t("دفعات مجاز","Attempts","Tentatives")}<input type="number" name="max_attempts" min={1} max={10} defaultValue={config.max_attempts||1} required/></label>
       <label>{t("تعداد سؤال","Questions per attempt","Questions par tentative")}<input type="number" name="draw_count" min={1} max={200} defaultValue={config.draw_count||1} required/></label>
       <label>{t("حد قبولی","Pass score","Seuil de réussite")}<input type="number" name="pass_score" min={0} step=".01" defaultValue={config.pass_score||""}/></label>
       <label>{t("نمره نهایی","Final score","Note finale")}<select name="scoring" defaultValue={config.scoring}><option value="last">{t("آخرین","Latest","Dernière")}</option><option value="best">{t("بهترین","Best","Meilleure")}</option></select></label>
       <button disabled={busy}>{submit}</button>
     </form>
   </section>}
   {config?.configured&&<>
     <section><header><h2>{t("بانک سؤال","Question bank","Banque de questions")} · {items.length}</h2>
       <Link href={"/exam?survey="+id} target="_blank">{t("صفحه داوطلب","Candidate page","Page candidat")}</Link></header>
       {itemForm()}{items.map(itemForm)}
     </section>
     <section><header><h2>{t("پاسخ‌ها","Attempts","Tentatives")} · {attempts?.count}</h2>
       <button disabled={busy} onClick={()=>setRevision(r=>r+1)}>{t("به‌روزرسانی","Refresh","Actualiser")}</button></header>
       {attempts?.results.map(a=><details key={a.id}><summary>{a.candidate_name||"#"+a.id} · {a.status} · {a.score??"—"} / {a.max_score??"—"}</summary>
         {a.display_order.map(q=>{
           const item=items.find(i=>i.id===q);
           const answer=a.raw_answers?.[q];const grade=a.grading?.[q];
           return <section key={q}><b>{item?.question_text||q}</b><p>{Array.isArray(answer)?answer.map(i=>item?.options[i]).join(" · "):answer}</p>
             {["submitted","graded"].includes(a.status)?<form onSubmit={e=>{
               e.preventDefault();void save(base+"attempts/"+a.id+"/grade/",{item_gradings:{[q]:Object.fromEntries(new FormData(e.currentTarget))}});
             }}><label>{points}<input type="number" name="points" min={0} max={item?.points} step=".01" required defaultValue={grade?.points}/></label>
             <label>{t("توضیح","Note","Remarque")}<input name="note" defaultValue={grade?.note}/></label><button disabled={busy}>{submit}</button></form>:grade?.points}
           </section>
         })}
         {a.status==="released"&&<button disabled={busy} onClick={()=>save(base+"attempts/"+a.id+"/certificate/",{})}>{t("صدور گواهی","Issue certificate","Créer un certificat")}</button>}
       </details>)}
       <header><button disabled={busy||page===1} onClick={()=>setPage(page-1)}>{t("قبلی","Previous","Précédent")}</button>{page}
         <button disabled={busy||page*50>=(attempts?.count||0)} onClick={()=>setPage(page+1)}>{t("بعدی","Next","Suivant")}</button></header>
     </section>
     <section>{config.released_at?<form onSubmit={e=>{e.preventDefault();void save(url+"unrelease/",Object.fromEntries(new FormData(e.currentTarget)))}}>
       <label>{reason}<input required name="reason"/></label><button disabled={busy}>{t("لغو انتشار","Withdraw results","Retirer les résultats")}</button></form>:
       <button disabled={busy} onClick={()=>window.confirm(t("آزمون بسته و نتایج منتشر شود؟","Close this exam and release results?","Fermer et publier les résultats ?"))&&save(url+"release/",{})}>{t("انتشار نتایج","Release results","Publier les résultats")}</button>}
       <details><summary>{t("ابطال گواهی","Revoke certificate","Révoquer un certificat")}</summary>
         <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);void save(base+"certificates/"+encodeURIComponent(String(f.get("code")))+"/revoke/",{reason:f.get("reason")})}}>
           <label>{t("کد","Code","Code")}<input required name="code"/></label>
           <label>{reason}<input required name="reason"/></label><button disabled={busy}>{submit}</button>
         </form>
       </details>
     </section>
   </>}
 </>
}
