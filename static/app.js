"use strict";
const $ = id => document.getElementById(id);

const pages = ["overview", "complaints", "analytics", "settings", "deployment"];
const flagNames = ["highlight_high_priority", "show_analytics", "department_assignment",
  "resolution_notes", "overdue_tracking", "csv_export", "urgent_first", "department_performance"];
let complaints = [], site = null, departments = [], currentPage = 1, watcher = null, saving = false;
const pageSize = 8;
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function set(id, value) { if ($(id)) $(id).textContent = value; }
function message(value, error = false) {
  set("message", value); $("message").className = error ? "error" : "success";
}
function navigate() {
  const name = location.hash.slice(1);
  const active = pages.includes(name) ? name : "overview";
  for (const p of pages) $(p).hidden = p !== active;
  document.querySelectorAll("[data-nav]").forEach(link => {
    const selected = link.hash === "#" + active;
    link.classList.toggle("active", selected);
    if (selected) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  });
}
window.addEventListener("hashchange", navigate);
navigate();
async function api(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  if (!["GET", "HEAD"].includes(method)) headers.set("X-CSRF-Token",
    document.querySelector('meta[name="csrf-token"]').content);
  const response = await fetch(path, {...options, headers, cache: "no-store"});
  let data = {};
  try { data = await response.json(); } catch (_) {}
  if (response.status === 401 && path !== "/api/deploy") {
    location.assign("/");
    throw Error("Sign in again.");
  }
  if (!response.ok) throw Error(data.error || "Request failed (" + response.status + ")");
  return data;
}
function priorityNames() { return site.priority_levels.map(tier=>tier.name); }
function urgentRank() { const names=priorityNames(); return names.includes("High")?names.indexOf("High"):names.length-1; }
function rank(row) { return priorityNames().indexOf(row.priority); }
function urgent(row) { return row.status !== "Resolved" && rank(row) >= urgentRank(); }
function statusChoices(row) {
  const stages=site.workflow;
  if(stages.join("|")==="Pending|In progress|Resolved") return stages;
  const index=stages.indexOf(row.status);
  return index<0?[row.status]:stages.slice(Math.max(0,index-1),index+2);
}
function timestamp(row) { return Date.parse(String(row.created_at).replace(" ", "T") + "Z"); }
function overdue(row) {
  return site.overdue_tracking && row.status !== "Resolved" &&
    Date.now() > Date.parse(row.deadline_at);
}
function fillOptions(select, values) {
  const previous = select.value;
  const first = select.options[0];
  select.replaceChildren(first);
  for (const value of values) {
    const option = el("option", value); option.value = value; select.append(option);
  }
  if (values.includes(previous)) select.value = previous;
}
function overview() {
  const resolved = complaints.filter(x => x.status === "Resolved").length;
  set("total", complaints.length);
  set("pending", complaints.filter(x => x.status === "Pending").length);
  set("progress", complaints.filter(x => !["Pending","Resolved"].includes(x.status)).length);
  set("resolved", resolved);
  const rate = complaints.length ? Math.round(100 * resolved / complaints.length) : 0;
  set("resolution-rate", rate + "%"); $("resolution-bar").value = rate;
  set("overdue-count", site.overdue_tracking ? complaints.filter(overdue).length : "Disabled");
  set("demo-count", complaints.filter(x => x.is_demo).length);
  const list = complaints.filter(urgent).sort((a,b)=>timestamp(a)-timestamp(b));
  set("urgent-count", list.length);
  const queue = $("urgent-list"); queue.replaceChildren();
  for (const row of list.slice(0, 5)) {
    const item = el("div", undefined, "urgent-row");
    item.append(el("strong", row.title), el("small", "#" + row.id + " · " + row.location + " · " + row.status));
    queue.append(item);
  }
  if (!list.length) queue.append(el("p", "No unresolved high-priority complaints.", "muted"));
}
function chart(container, entries, max) {
  if (!container) return;
  container.replaceChildren();
  for (const [name, count, value] of entries) {
    const row = el("div", undefined, "analytics-row"), bar = el("progress");
    bar.max = Math.max(max, 1); bar.value = count;
    bar.setAttribute("aria-label", name + " " + value);
    row.append(el("span", name), bar, el("strong", value)); container.append(row);
  }
}
function analytics() {
  const categories = [...new Set([...site.categories, ...complaints.map(x=>x.category)])];
  const counts = categories.map(c => {
    const n = complaints.filter(x=>x.category===c).length; return [c,n,String(n)];
  });
  chart($("analytics-rows"), counts, Math.max(...counts.map(x=>x[1]),1));
  const teams = departments.map(d=> {
    const rows = complaints.filter(x=>x.department===d);
    const n = rows.filter(x=>x.status==="Resolved").length;
    return [d, rows.length ? Math.round(n/rows.length*100) : 0, n + "/" + rows.length];
  });
  chart($("department-rows"), teams, 100);
}
async function saveField(row, field, value, control) {
  if (saving) return;
  saving = true;
  const controls = [...$("complaint-list").querySelectorAll("select,textarea,button")];
  controls.forEach(item=>item.disabled=true);
  try {
    const updated = await api("/api/complaints/" + row.id, {method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify({[field]:value})});
    const index = complaints.findIndex(x=>x.id===row.id);
    if(index!==-1) complaints[index]=updated;
    message("Complaint #" + row.id + " updated.");
    render();
  } catch(error) {
    message(error.message,true);
    if (control && control.tagName === "SELECT") control.value = row[field];
  } finally { saving = false; controls.forEach(item=>item.disabled=false); }
}
function control(row, field, name, choices) {
  const label=el("label",name), select=el("select");
  for(const value of choices) { const option=el("option",value); option.value=value; select.append(option); }
  select.value=row[field];
  select.addEventListener("change",()=>saveField(row,field,select.value,select));
  label.append(select); return label;
}
function complaintCard(row) {
  const card=el("article",undefined,"issue"+(site.highlight_high_priority&&urgent(row)?" urgent-issue":""));
  const head=el("div",undefined,"issue-heading"), text=el("div"), tags=el("div",undefined,"tags");
  text.append(el("small","CF-"+String(row.id).padStart(3,"0")),el("h3",row.title));
  tags.append(el("span",row.priority+" priority","pill "+(rank(row)>=urgentRank()?"high":rank(row)>=Math.floor(priorityNames().length/2)?"medium":"low")),el("span",row.status,"pill "+(row.status==="Resolved"?"resolved":"")));
  if(overdue(row)) tags.append(el("span","Overdue","pill overdue"));
  if(row.review_flag) tags.append(el("span","Needs review","pill overdue"));
  if(row.is_demo) tags.append(el("span","Demo","pill demo"));
  head.append(text,tags);
  const meta=el("p",row.location+" · "+row.category+" · "+row.department,"muted");
  const description=el("p",row.description), controls=el("div",undefined,"controls");
  controls.append(control(row,"status","Status",statusChoices(row)),control(row,"priority","Priority",priorityNames()),
    control(row,"category","Category",[...new Set([...site.categories,row.category])]));
  if(site.department_assignment) {
    const dept=control(row,"department","Department",departments);
    const route=site.department_routes[row.category]||site.fallback_department;
    if(route && route!==row.department) {
      const apply=el("button","Apply routing: "+route,"link-button");
      apply.type="button";apply.addEventListener("click",()=>saveField(row,"department",route,apply));
      dept.append(apply);
    }
    controls.append(dept);
  }
  card.append(head,meta,description,el("small","Received "+row.created_at+" UTC"),controls);
  if(site.overdue_tracking && row.status!=="Resolved") {
    const due=new Date(row.deadline_at);
    const hours=Math.ceil((due.getTime()-Date.now())/3600000);
    card.append(el("p","Resolution deadline: "+due.toLocaleString()+" · "+(hours<=0?"Overdue":hours+"h remaining"),"deadline"));
  }
  if(site.resolution_notes) {
    const notes=el("label","Resolution notes","notes"), input=el("textarea"), button=el("button","Save notes","secondary");
    input.value=row.resolution_notes||""; input.rows=2; input.maxLength=1000;
    button.type="button"; button.addEventListener("click",()=>saveField(row,"resolution_notes",input.value,button));
    notes.append(input,button); card.append(notes);
  }
  const fields=site.custom_fields.filter(f=>!f.category||f.category===row.category);
  if(fields.length) {
    const section=el("section",undefined,"custom-values");
    section.append(el("h4","Custom complaint information"));
    for(const f of fields) {
      const label=el("label",f.label+(f.required?" (required for resolution)":""));
      const value=row.custom_values?.[f.id];
      let input;
      if(f.type==="select") input=choice(["",...f.options],value??"");
      else if(f.type==="textarea") {input=el("textarea");input.maxLength=1000;input.value=value??"";}
      else {input=el("input");input.type=f.type==="checkbox"?"checkbox":f.type; if(f.type==="checkbox")input.checked=value===true;else input.value=value??"";}
      if(f.type==="number")input.step="any";
      const save=button("Save",()=>{
        const next=f.type==="checkbox"?input.checked:input.value===""?null:f.type==="number"?Number(input.value):input.value;
        saveField(row,"custom_values",{[f.id]:next},save);
      });
      label.append(input,save);section.append(label);
    }
    card.append(section);
  }
  const review=button(row.review_flag?"Clear review flag":"Flag for review",()=>saveField(row,"review_flag",!row.review_flag,review));
  card.append(review);
  if(row.status!=="Resolved"&&row.resolution_blockers?.length)
    card.append(el("p","Before resolution: "+row.resolution_blockers.join("; "),"deadline"));
  return card;
}
function filtered() {
  const q=$("search").value.trim().toLowerCase();
  const fields=["status","category","priority","department","location"];
  const rows=complaints.filter(row=>{
    const text=[row.id,row.title,row.description,row.location,row.category,row.department].join(" ").toLowerCase();
    return (!q||text.includes(q))&&fields.every(field=>!$(field+"-filter").value||row[field]===$(field+"-filter").value)&&
      (!$("overdue-filter")?.checked||overdue(row));
  });
  const sort=$("sort").value;
  rows.sort((a,b)=>{
    if(sort==="oldest") return timestamp(a)-timestamp(b)||a.id-b.id;
    if(sort==="urgent") {
      const sortRank=row=>row.status==="Resolved"?-1:rank(row);
      return sortRank(b)-sortRank(a)||Number(overdue(b))-Number(overdue(a))||timestamp(a)-timestamp(b)||a.id-b.id;
    }
    return timestamp(b)-timestamp(a)||b.id-a.id;
  });
  return rows;
}
function render() {
  if(!site) return;
  overview(); analytics();
  fillOptions($("location-filter"),[...new Set(complaints.map(x=>x.location))].sort());
  fillOptions($("category-filter"),[...new Set([...site.categories,...complaints.map(x=>x.category)])]);
  const rows=filtered(), totalPages=Math.max(1,Math.ceil(rows.length/pageSize));
  currentPage=Math.min(currentPage,totalPages);
  const list=$("complaint-list"); list.replaceChildren();
  for(const row of rows.slice((currentPage-1)*pageSize,currentPage*pageSize)) list.append(complaintCard(row));
  if(!rows.length) list.append(el("p","No matching complaints.","empty"));
  set("result-count",rows.length+" matching complaints");
  set("page-count","Page "+currentPage+" of "+totalPages);
  $("previous").disabled=currentPage<=1; $("next").disabled=currentPage>=totalPages;
}
async function load() {
  try {
    const [config, rows] = await Promise.all([api("/api/site"),api("/api/complaints")]);
    site=config.site; departments=config.departments; complaints=rows;
    if(!draft) initRules();
    render();
  } catch(error) { message(error.message,true); }
}
for(const id of ["search","status-filter","category-filter","priority-filter","department-filter","location-filter","sort","overdue-filter"]) {
  $(id)?.addEventListener(id==="search"?"input":"change",()=>{currentPage=1;render();});
}
$("clear-filters").addEventListener("click",()=>{
  for(const id of ["search","status-filter","category-filter","priority-filter","department-filter","location-filter"]) $(id).value="";
  if($("overdue-filter")) $("overdue-filter").checked=false;
  $("sort").value=site?.urgent_first?"urgent":"newest"; currentPage=1;render();
});
$("previous").addEventListener("click",()=>{currentPage--;render();});
$("next").addEventListener("click",()=>{currentPage++;render();});
$("refresh").addEventListener("click",load);

const form=$("deployment-form"), submit=form.querySelector("button[type=submit]");
let draft=null, previewHash=null;
function ruleMessage(text,error=false) {
  set("rule-message",text); $("rule-message").className=error?"error":"success";
}
function dirty() {
  previewHash=null;submit.disabled=true;
  set("impact-result","Configuration changed. Preview again before deployment.");
}
function initRules() {
  draft={workflow:[...site.workflow],priority_levels:site.priority_levels.map(t=>({...t})),
    departments:[...site.departments],department_routes:{...site.department_routes},
    fallback_department:site.fallback_department,
    automation_rules:structuredClone(site.automation_rules),
    custom_fields:structuredClone(site.custom_fields),
    resolution_policies:structuredClone(site.resolution_policies),
    replacements:{status:{},priority:{},department:{}}};
  dirty();renderRules();
}
function button(label,action,disabled=false) {
  const b=el("button",label,"secondary rule-button");b.type="button";b.disabled=disabled;
  b.addEventListener("click",action);return b;
}
function choice(values,current) {
  const select=el("select");
  for(const item of values) {
    const [value,label]=Array.isArray(item)?item:[item,item];
    const option=el("option",label||"—");option.value=value;select.append(option);
  }
  select.value=current;
  return select;
}
function bindText(label,value,setter,type="text") {
  const wrap=el("label",label),input=el("input");input.type=type;input.value=value??"";
  if(type==="number")input.step="1";
  input.addEventListener("input",()=>{setter(type==="number"?(input.value===""?null:Number(input.value)):input.value);dirty();});
  wrap.append(input);return wrap;
}
function bindChoice(label,values,current,setter,refresh=false) {
  const wrap=el("label",label),select=choice(values,current);
  select.addEventListener("change",()=>{setter(select.value);dirty();if(refresh)renderRules();});
  wrap.append(select);return wrap;
}
function bindCheck(label,current,setter) {
  const wrap=el("label",label),input=el("input");input.type="checkbox";input.checked=current;
  input.addEventListener("change",()=>{setter(input.checked);dirty();});wrap.append(input);return wrap;
}
function move(list,index,delta) {
  const other=index+delta;if(other<0||other>=list.length)return;
  [list[index],list[other]]=[list[other],list[index]];dirty();renderRules();
}
function listNames(kind) {
  if(kind==="status")return draft.workflow;
  if(kind==="priority")return draft.priority_levels.map(x=>x.name);
  return draft.departments;
}
function originalNames(kind) {
  if(kind==="status")return site.workflow;
  if(kind==="priority")return site.priority_levels.map(x=>x.name);
  return site.departments;
}
function updateReferences(kind,old,target) {
  const map=draft.replacements[kind];
  for(const key of Object.keys(map))if(map[key]===old)map[key]=target;
  if(originalNames(kind).includes(old))map[old]=target;
  for(const key of Object.keys(map))if(key===map[key])delete map[key];
  if(kind==="department") {
    for(const key of Object.keys(draft.department_routes))
      if(draft.department_routes[key]===old)draft.department_routes[key]=target;
    if(draft.fallback_department===old)draft.fallback_department=target;
  }
  for(const r of draft.automation_rules) {
    if(r.field===kind&&r.value===old)r.value=target;
    if(r.action===kind&&r.target===old)r.target=target;
  }
  for(const p of draft.resolution_policies)
    if(p.scope===kind&&p.value===old)p.value=target;
}
function validName(kind,name,old="") {
  return name.length>0&&name.length<=40&&(!old||name.toLowerCase()!==old.toLowerCase())&&!listNames(kind).some(n=>n!==old&&n.toLowerCase()===name.toLowerCase())
    &&!Object.keys(site.aliases[kind]).some(n=>n.toLowerCase()===name.toLowerCase())
    &&!(originalNames(kind).includes(name)&&name!==old);
}
function editNameRow(kind,list,index,protectedName=false) {
  const entry=list[index],name=kind==="priority"?entry.name:entry;
  const row=el("div",undefined,"rule-row manage-row"), controls=el("div",undefined,"rule-actions");
  const input=el("input");input.value=name;input.maxLength=40;input.disabled=protectedName;
  input.setAttribute("aria-label","Name for "+name);
  controls.append(button("Rename",()=>{
    const next=input.value.trim();if(next===name)return;
    if(!validName(kind,next,name)){ruleMessage("Choose a unique active name; retired names cannot be reused.",true);return;}
    if(kind==="priority")entry.name=next;else list[index]=next;
    updateReferences(kind,name,next);dirty();renderRules();
  },protectedName));
  const last=list.length-1;
  controls.append(button("↑",()=>move(list,index,-1),index===0||(kind==="status"&&(index<=1||index===last))),
    button("↓",()=>move(list,index,1),index===last||(kind==="status"&&(index===0||index>=last-1))));
  row.append(input);
  if(kind==="priority") {
    const label=bindText("Deadline (hours)",entry.hours,v=>entry.hours=v,"number");
    const n=label.querySelector("input");n.min=1;n.max=720;row.append(label);
  }
  row.append(controls);
  if(!protectedName&&list.length>1) {
    const substitute=choice([["","Choose replacement"],...listNames(kind).filter(x=>x!==name&&(kind!=="status"||x!=="Resolved"))],"");
    const del=button("Retire / delete",()=>{
      if(!substitute.value){ruleMessage("Choose a replacement before retiring "+name,true);return;}
      updateReferences(kind,name,substitute.value);list.splice(index,1);dirty();renderRules();
    });
    const replacement=el("div",undefined,"replacement");replacement.append(substitute,del);row.append(replacement);
  }
  return row;
}
function cardActions(items,i) {
  const a=el("div",undefined,"rule-actions");
  a.append(button("↑",()=>move(items,i,-1),i===0),
    button("↓",()=>move(items,i,1),i===items.length-1),
    button("Delete",()=>{items.splice(i,1);dirty();renderRules();}));
  return a;
}
const conditionNames=[["category","Category"],["status","Status"],["priority","Priority"],["department","Department"],["location","Location"],["overdue_hours","Hours overdue"]];
function conditionValues(field) {
  if(field==="category")return site.categories;
  if(["status","priority","department"].includes(field))return listNames(field);
  return [];
}
function renderRules() {
  $("workflow-editor").replaceChildren(...draft.workflow.map((n,i)=>editNameRow("status",draft.workflow,i,["Pending","Resolved"].includes(n))));
  $("priority-editor").replaceChildren(...draft.priority_levels.map((n,i)=>editNameRow("priority",draft.priority_levels,i)));
  $("team-list").replaceChildren(...draft.departments.map((n,i)=>editNameRow("department",draft.departments,i,n==="Unassigned")));
  const fallback=$("fallback-team");fallback.replaceChildren(...choice(draft.departments,draft.fallback_department).options);
  fallback.value=draft.fallback_department;
  fallback.onchange=()=>{draft.fallback_department=fallback.value;dirty();};
  const routing=$("routing-editor");routing.replaceChildren();
  for(const category of site.categories) {
    const row=el("div",undefined,"rule-row route-rule");
    const select=choice([["","Use default ("+draft.fallback_department+")"],...draft.departments],draft.department_routes[category]||"");
    select.addEventListener("change",()=>{draft.department_routes[category]=select.value||null;dirty();});
    row.append(el("strong",category),select,button("Use default",()=>{draft.department_routes[category]=null;dirty();renderRules();}));
    routing.append(row);
  }
  const newTeam=$("new-category-team"),previous=newTeam.value;
  newTeam.replaceChildren(...choice(draft.departments,previous).options);
  newTeam.value=draft.departments.includes(previous)?previous:draft.fallback_department;

  const rules=$("automation-editor");rules.replaceChildren();
  draft.automation_rules.forEach((r,i)=>{
    const row=el("div",undefined,"builder-card");
    const f=el("div",undefined,"builder-grid");
    f.append(bindText("Rule name",r.name,v=>r.name=v),
      bindChoice("IF",conditionNames,r.field,v=>{
        r.field=v;r.operator=v==="overdue_hours"?"at_least":"equals";
        r.value=v==="overdue_hours"?24:v==="location"?"":conditionValues(v)[0];
      },true));
    const ops=r.field==="overdue_hours"?[["at_least","At least"]]:r.field==="location"?[["equals","Equals"],["not_equals","Not equal"],["contains","Contains"]]:[["equals","Equals"],["not_equals","Not equal"]];
    f.append(bindChoice("Condition",ops,r.operator,v=>r.operator=v));
    f.append(r.field==="overdue_hours"?bindText("Hours",r.value,v=>r.value=v,"number"):
      r.field==="location"?bindText("Location",r.value,v=>r.value=v):
      bindChoice("Value",conditionValues(r.field),r.value,v=>r.value=v));
    f.append(bindChoice("THEN",[["priority","Set priority"],["department","Assign department"],["review_flag","Flag for review"]],r.action,v=>{r.action=v;r.target=v==="review_flag"?true:listNames(v)[0];},true));
    if(r.action!=="review_flag")f.append(bindChoice("Target",listNames(r.action),r.target,v=>r.target=v));
    f.append(bindCheck("Enabled",r.enabled,v=>r.enabled=v));
    row.append(f,cardActions(draft.automation_rules,i));rules.append(row);
  });
  const fields=$("field-editor");fields.replaceChildren();
  draft.custom_fields.forEach((f,i)=>{
    const row=el("div",undefined,"builder-card"),grid=el("div",undefined,"builder-grid");
    grid.append(bindText("Field label",f.label,v=>f.label=v),
      bindChoice("Data type",["text","number","date","select","checkbox","textarea"],f.type,v=>{f.type=v;f.options=v==="select"?["Option 1"]:[];},true),
      bindChoice("Category",[["","All complaints"],...site.categories],f.category,v=>f.category=v),
      bindCheck("Required for resolution",f.required,v=>f.required=v));
    if(f.type==="select")grid.append(bindText("Options (comma-separated)",f.options.join(", "),v=>f.options=v.split(",").map(x=>x.trim()).filter(Boolean)));
    row.append(grid,cardActions(draft.custom_fields,i));fields.append(row);
  });
  const policies=$("policy-editor");policies.replaceChildren();
  draft.resolution_policies.forEach((p,i)=>{
    const row=el("div",undefined,"builder-card"),grid=el("div",undefined,"builder-grid");
    grid.append(bindText("Policy name",p.name,v=>p.name=v),
      bindChoice("Scope",[["all","All complaints"],["category","Category"],["priority","Priority"]],p.scope,v=>{p.scope=v;p.value=v==="all"?"":conditionValues(v)[0];},true));
    if(p.scope!=="all")grid.append(bindChoice("Applies to",conditionValues(p.scope),p.value,v=>p.value=v));
    grid.append(bindChoice("Requirement",[["notes","Resolution notes"],["department","Department assigned"],["review_cleared","Review flag cleared"],["field_filled","Custom field filled"],["field_checked","Checkbox checked"]],p.requirement,v=>{p.requirement=v;p.field_id="";},true));
    if(p.requirement.startsWith("field_"))grid.append(bindChoice("Custom field",[["","Choose field"],...draft.custom_fields.filter(f=>p.requirement!=="field_checked"||f.type==="checkbox").map(f=>[f.id,f.label])],p.field_id,v=>p.field_id=v));
    row.append(grid,cardActions(draft.resolution_policies,i));policies.append(row);
  });
}
function addName(inputId,kind,limit,insert) {
  if(!draft)return;const input=$(inputId),name=input.value.trim();
  if(!validName(kind,name)||listNames(kind).length>=limit){ruleMessage("Use a unique name (1–40 characters) within the maximum.",true);return;}
  insert(name);input.value="";dirty();renderRules();
}
$("add-stage").addEventListener("click",()=>addName("new-stage","status",12,n=>draft.workflow.splice(draft.workflow.length-1,0,n)));
$("add-priority").addEventListener("click",()=>addName("new-priority","priority",10,n=>draft.priority_levels.push({name:n,hours:draft.priority_levels.at(-1).hours})));
$("add-department").addEventListener("click",()=>addName("new-department","department",24,n=>draft.departments.push(n)));
$("add-automation").addEventListener("click",()=>{if(!draft||draft.automation_rules.length>=30)return;draft.automation_rules.push({name:"New rule",field:"category",operator:"equals",value:site.categories[0],action:"priority",target:listNames("priority").at(-1),enabled:true});dirty();renderRules();});
$("add-field").addEventListener("click",()=>{if(!draft||draft.custom_fields.length>=18)return;const id="f_"+Array.from(crypto.getRandomValues(new Uint8Array(8)),b=>b.toString(16).padStart(2,"0")).join("");draft.custom_fields.push({id,label:"New field",type:"text",required:false,category:"",options:[]});dirty();renderRules();});
$("add-policy").addEventListener("click",()=>{if(!draft||draft.resolution_policies.length>=30)return;draft.resolution_policies.push({name:"New policy",scope:"all",value:"",requirement:"notes",field_id:""});dirty();renderRules();});
function releasePayload() {
  const fields=form.elements, payload={name:fields.name.value,theme:fields.theme.value,announcement:fields.announcement.value,new_category:fields.new_category.value,
    overdue_hours:Number(fields.overdue_hours.value),...structuredClone(draft)};
  if(payload.new_category.trim())payload.department_routes[payload.new_category.trim()]=$("new-category-team").value;
  for(const field of flagNames)payload[field]=fields[field].checked;
  return payload;
}
form.addEventListener("input",event=>{if(event.target.name==="admin_key")return;dirty();});
form.addEventListener("change",event=>{if(event.target.name==="admin_key")return;dirty();});
$("preview-release").addEventListener("click",async()=>{
  if(!draft)return;const btn=$("preview-release");btn.disabled=true;
  const payload=releasePayload();const snapshot=JSON.stringify(payload);
  try{
    const result=await api("/api/deploy/preview",{method:"POST",headers:{"Content-Type":"application/json"},body:snapshot});
    if(snapshot!==JSON.stringify(releasePayload())){dirty();return;}
    const box=$("impact-result");box.replaceChildren();
    box.append(el("strong",result.changed.length?"Validated configuration":"No configuration changes"),
      el("p","Changed sections: "+(result.changed.join(", ")||"None")),
      el("p",result.affected_complaints+" complaints remapped · "+result.deadline_changes+" deadline changes · "+result.archived_fields+" fields archived"),
      el("p","Open complaints with unmet resolution requirements: "+result.before_blocked+" → "+result.after_blocked));
    for(const m of result.migrations)box.append(el("p",m.field+": "+m.from+" → "+m.to+" ("+m.complaints+" complaints)"));
    if(result.invalid_custom_values){box.append(el("p",result.invalid_custom_values+" incompatible stored values. Correct them before deploying.","error"));previewHash=null;submit.disabled=true;}
    else{previewHash=result.hash;submit.disabled=false;}
  }catch(error){set("impact-result",error.message);previewHash=null;submit.disabled=true;}finally{btn.disabled=false;}
});
$("reset-draft").addEventListener("click",()=>{if(!site)return;form.reset();initRules();ruleMessage("Draft reset to deployed configuration.");});
$("run-automation").addEventListener("click",async()=>{
  const btn=$("run-automation");btn.disabled=true;
  try{const r=await api("/api/automation/run",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});await load();message("Automation updated "+r.updated+" complaints.");}
  catch(e){message(e.message,true);}finally{btn.disabled=false;}
});
function releaseMessage(text,error=false) {
  set("deploy-message",text); $("deploy-message").className=error?"error":"success"; set("release-state",text);
}
function recordCommit(commit) {
  set("release-commit",commit.slice(0,12));
  $("commit-link").href="https://github.com/Bhoomika023/campusfix/commit/"+commit;
  $("commit-link").hidden=false;
}
function stopWatching() { if(watcher!==null) clearInterval(watcher); watcher=null; }
async function health() {
  try {
    const result=await api("/health");
    if(result.status!=="ok") throw Error("Unhealthy");
    set("health","● System online"); $("health").className="health";
    set("release-health","Healthy");set("release-version",result.version);
    if(watcher===null && String(result.version)!==$(
      "app-version").textContent.trim()) location.reload();
  } catch(_) {set("health","● Service unavailable");$("health").className="health offline";set("release-health","Unavailable");}
}
function watch(commit) {
  stopWatching();
  const start=Date.now();let checking=false;
  watcher=setInterval(async()=>{
    if(Date.now()-start>15*60*1000) {
      stopWatching();submit.disabled=false;
      releaseMessage("Not confirmed after 15 minutes. Check Jenkins before retrying.",true);return;
    }
    if(checking)return;checking=true;
    try {
      const h=await api("/health"), ver=String(h.version||"").toLowerCase();
      if(h.status==="ok"&&/^[a-f0-9]{7,40}$/.test(ver)&&commit.toLowerCase().startsWith(ver)) {
        stopWatching();releaseMessage("New release is healthy. Sign in again after reload.");
        location.reload();
      }
    }catch(_){}finally{checking=false;}
  },5000);
}
form.addEventListener("submit",async event=>{
  event.preventDefault();if(!draft||!previewHash)return;submit.disabled=true;releaseMessage("Submitting configuration to GitHub…");
  const fields=form.elements, payload={...releasePayload(),admin_key:fields.admin_key.value,preview_hash:previewHash};
  try {
    const result=await api("/api/deploy",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
    if(result.status==="unchanged"){releaseMessage(result.message);submit.disabled=false;return;}
    if(result.status!=="committed"||!(/^[a-f0-9]{40}$/i.test(result.commit)))throw Error("Unexpected deployment response; check GitHub.");
    recordCommit(result.commit);
    try{sessionStorage.setItem("campusfix-requested-release",result.commit);}catch(_){}
    releaseMessage("Committed to GitHub. Waiting for Jenkins and container deployment.");
    watch(result.commit);location.hash="deployment";
  }catch(error){releaseMessage(error.message,true);submit.disabled=false;}
  finally{fields.admin_key.value="";payload.admin_key="";}
});
try{
  const commit=sessionStorage.getItem("campusfix-requested-release");
  if(commit&&/^[a-f0-9]{40}$/i.test(commit)){
    recordCommit(commit);
    const version=$("app-version").textContent.trim().toLowerCase();
    if(/^[a-f0-9]{7,40}$/.test(version)&&commit.toLowerCase().startsWith(version)){
      releaseMessage("Requested release is running.");
    }else{releaseMessage("Previous request recorded. Check Jenkins for its outcome.");}
  }
}catch(_){}
load();health();setInterval(health,15000);
