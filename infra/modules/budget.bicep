// Monthly cost budget on the environment resource group (week 6: actual 50/80/100 %, forecast 100 %).
// Notifies the e-mail list, the alert action group and the resource group Owners, so it works before e-mails are known.
param name string

@description('Monthly budget amount in the billing currency.')
param amount int

@description('First day of the current month, yyyy-MM-01.')
param startDate string

param contactEmails array = []

@description('Action group (alerts.bicep) that also receives budget alerts. Empty = none.')
param actionGroupId string = ''

var recipients = {
  enabled: true
  operator: 'GreaterThanOrEqualTo'
  contactEmails: contactEmails
  contactGroups: empty(actionGroupId) ? [] : [
    actionGroupId
  ]
  contactRoles: [
    'Owner'
  ]
}

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: name
  properties: {
    category: 'Cost'
    amount: amount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: startDate
    }
    notifications: {
      actual50: union(recipients, {
        threshold: 50
        thresholdType: 'Actual'
      })
      actual80: union(recipients, {
        threshold: 80
        thresholdType: 'Actual'
      })
      actual100: union(recipients, {
        threshold: 100
        thresholdType: 'Actual'
      })
      forecast100: union(recipients, {
        threshold: 100
        thresholdType: 'Forecasted'
      })
    }
  }
}
