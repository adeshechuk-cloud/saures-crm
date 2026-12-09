/* SAURES adaptation of TailAdmin AppLayout / AppSidebarHeader architecture.
 * Upstream reference and MIT notice: design/references/tailadmin/layout/.
 * Existing state-driven routing is retained; no react-router or Base UI dependency. */
import React,{type ReactNode} from 'react';
export function AppLayout({collapsed,sidebar,header,children}:{collapsed:boolean;sidebar:ReactNode;header:ReactNode;children:ReactNode}){
 return <div className={'crm-shell tail-layout'+(collapsed?' is-collapsed':'')}><a className="skip-link" href="#workspace">К содержанию</a>{sidebar}<div className="tail-inset">{header}<div className="app-content" id="workspace" tabIndex={-1}>{children}</div></div></div>;
}
