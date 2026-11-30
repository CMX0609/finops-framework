# Step 4.4: dashboard page through CloudFront (2026-11-30)

Design document 14.4. Files dashboard/index.html, dashboard/app.js, dashboard/chart.umd.min.js (Chart.js 4.6.2), uploaded by deploy.sh.

## Before upload (local checks)

| Check | Result |
| --- | --- |
| Palette validator (dataviz skill), slots 1-3 | Light #257de0, #f47230, #00b894 and dark #338ced, #e76624, #00a888: all checks pass; light-mode contrast warning for slots 2-3 met by the table view under every chart |
| Headless Chrome, light and dark | Rendered against the first live data.json (run 5d0b55d4-9fe), a synthetic file with a recovery rate and anomalies, and no data.json ("No report yet" panel). No script errors in any |

## Upload and checks (2026-11-30 19:4x MYT)

| Check | Result |
| --- | --- |
| `DEPLOY_CONFIRM=true ./deploy.sh` | finops-foundation and finops-framework: No changes to deploy. "Uploading the dashboard page to s3://finops-reports-048792022733-ap-southeast-1/dashboard/", "Dashboard: https://dt1x3vdyam2wu.cloudfront.net/" |
| `curl` through CloudFront | `/` 200 text/html; charset=utf-8 · `/app.js` 200 text/javascript; charset=utf-8 · `/chart.umd.min.js` 200 text/javascript; charset=utf-8 · `/data.json` 200 application/json |
| Page headers | Cache-Control max-age=300, X-Cache Miss from cloudfront |
| Chart.js integrity | sha256sum of the repository file and of the copy served by CloudFront both 3f288f4f26882c26b58931fb586a9b4f30370b5de38d69dc005b0bd05b08e113 |
| Browser (dark mode) | Page loads at https://dt1x3vdyam2wu.cloudfront.net/: run 5d0b55d4-9fe, spend last 30 days $0.73, waste still open $0.00, estimated saving $32.49, recovery n/a; all charts drawn (dashboard-before-reload-20261130.png) |

## M4 bullet: a new data.json shows on the next page load

| Step | Result |
| --- | --- |
| Manual reporter run | run_id 3672e5da-630, costs/year=2026/month=11/day=30/ce-20261130T114506Z-3672e5da-630.json, open 0, removed 8 / USD 32.49, recovery null |
| Normal reload (F5) of the open page | Header "Report generated 2026-11-30T11:45:06Z (run 3672e5da-630)" (dashboard-after-reload-20261130.png) |
| `curl -s <dashboard>/data.json \| grep -o '"run_id": "[^"]*"'` | "run_id": "3672e5da-630" |

With Step 4.2's access test (the bucket and paths outside dashboard/ return 403), this meets the M4 bullet "Dashboard loads through CloudFront, the bucket stays private, and a new data.json shows on the next page load".
