function logAudit(actor,action,detail,c){S.audit.unshift({t:tick(1),actor,action,detail,case:c?c.id:'-'})}
