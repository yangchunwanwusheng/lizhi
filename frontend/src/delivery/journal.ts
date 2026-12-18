import type { DeliveryReport } from './meter'

/** This prefix is removed by WorkspaceEntry.logout. No media, transcripts or face landmarks are stored here. */
const prefix = (sessionId:string) => 'pp_interview_draft:delivery:' + sessionId + '/'
const temporary = new Map<string,DeliveryReport>()
export const changedEvent='pp:delivery-updated'
function notify() {
  window.dispatchEvent(new Event(changedEvent))
}
export function keepReport(sessionId:string|undefined,turnId:string|undefined,report?:DeliveryReport) {
  if(!sessionId || !turnId || !report)return
  const key=prefix(sessionId)+turnId
  try {
    sessionStorage.setItem(key, JSON.stringify({...report,savedAt:Date.now()}))
    temporary.delete(key)
  } catch { temporary.set(key,report) }
  notify()
}
export function readReport(sessionId:string,turnId:string) {
  const key=prefix(sessionId)+turnId
  const pending=temporary.get(key)
  if(pending)return {report:pending,volatile:true}
  try{
    const raw=sessionStorage.getItem(key)
    if(!raw)return
    const report=JSON.parse(raw) as DeliveryReport
    if (Number.isFinite(report.seconds) && Array.isArray(report.trace) && Array.isArray(report.moments)) {
      return {report,volatile:false}
    }
  } catch {return}
}
export function latestReport(sessionId:string){
  const head=prefix(sessionId)
  try {
    let latest:DeliveryReport|undefined
    let at=0
    for (const key of Object.keys(sessionStorage)){
      if (!key.startsWith(head))continue
      const r=readReport(sessionId,key.slice(head.length))?.report as (DeliveryReport & {savedAt?:number})|undefined
      if(r?.savedAt && r.savedAt>=at){latest=r;at=r.savedAt}
    }
    return latest
  } catch {return undefined}
}
export function clearReports(sessionId:string) {
  const head=prefix(sessionId)
  for(const key of temporary.keys())if(key.startsWith(head))temporary.delete(key)
  try {
    for(const key of Object.keys(sessionStorage)){
      if(key.startsWith(head))sessionStorage.removeItem(key)
    }
  } finally {notify()}
}
