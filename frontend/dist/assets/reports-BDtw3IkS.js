import{d as p,q as o}from"./index-cjdf4j1z.js";/**
 * @license lucide-react v0.460.0 - ISC
 *
 * This source code is licensed under the ISC license.
 * See the LICENSE file in the root directory of this source tree.
 */const d=p("Download",[["path",{d:"M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4",key:"ih7n3h"}],["polyline",{points:"7 10 12 15 17 10",key:"2ggqvy"}],["line",{x1:"12",x2:"12",y1:"15",y2:"3",key:"1vk2je"}]]);async function l(){return(await o.get("/api/reports/")).data}async function y(e){return(await o.get(`/api/reports/${e}/html`,{responseType:"text"})).data}async function u(e,a){const s=await o.get(`/api/reports/${e}/pdf`,{responseType:"blob"}),r=new Blob([s.data],{type:"application/pdf"}),n=window.URL.createObjectURL(r),t=document.createElement("a");t.href=n;const c=(a||"Report").replace(/[^a-zA-Z0-9_-]/g,"_");t.download=`FinovaX_Executive_Report_${c}_${e.slice(0,8)}.pdf`,document.body.appendChild(t),t.click(),document.body.removeChild(t),window.URL.revokeObjectURL(n)}export{d as D,u as d,y as g,l};
