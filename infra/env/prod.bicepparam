using '../main.bicep'

param environmentName = 'prod'
param location = 'swedencentral'
param searchSku = 'basic'
param tags = {
  costCenter: 'internal-portal'
  owner: 'portal-team'
}
param apiClientId = '' // TODO: backend API app registration (prod)
param corsAllowedOrigins = [] // TODO: portal production origin(s)
param minicodeSiteId = '' // TODO: after Sites.Selected grant
param monthlyBudget = 300
param budgetContactEmails = [] // optional extra recipients; RG Owners + alertEmails always get budget alerts
param alertEmails = [] // TODO: ops / portal team e-mail(s) for alerts and budget
