# Mock biller contracts (draft)

Owner: Yasser. The instructors give the contract in the brief (section 2.4); write the details here.

| Biller | Protocol | Latency | Behaviour |
| --- | --- | --- | --- |
| ElectroCo | REST / JSON | under 1 s | Inquiry by meter number, immediate confirmation |
| AquaCo | SOAP-style XML over HTTP | 2 to 4 s | Different field names and error codes, rejects payments above the bill amount |
| TopUpNet | REST / JSON, async | accepted first | Calls our callback URL later with success or failed |
| NetCo (optional) | Daily batch CSV | next morning | No live inquiry |

TODO: endpoints, request/response examples, error-code tables, failure-injection switches (delay, fail, duplicate callback).
