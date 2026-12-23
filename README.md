# AI-Egate

An airport passenger verification kiosk simulation. This portfolio edition shares the source of a collaborative project by QLDA-RBAI-NHOM2. It is intended for local demonstrations and development.

## Workflow

The kiosk reads a boarding pass and an identity QR code. The backend checks the ticket and identity, requests a blink sequence and compares a face embedding with the reference for the claimed identity. The rule engine combines the results. A simulated response does not establish biometric accuracy.

## Source layout

- frontend — React and TypeScript kiosk, browser camera, session handling and admin views
- backend — FastAPI endpoints, session state, decision rules and database adapters
- ai — QR decoding, MediaPipe eye landmarks, ArcFace embeddings and evaluation scripts
- db and scripts — PostgreSQL schema and development utilities

## Frontend development

Use Node.js 24 and npm in the frontend directory.

```sh
npm ci
npm test
npm run dev
```

For Python dependencies, see backend/requirements.txt and ai/requirements_venv312.txt. Real biometric verification needs separately provisioned local models, reference data, validated thresholds and a configured backend. This repository excludes real passenger data, camera captures, training artifacts, private environment settings, operational records and internal documentation. Test fixtures use synthetic data.

## Contributors

- Nguyễn Xuân Nhật — kiosk frontend
- Nguyễn Công Thành — database, synthetic data and QR fixtures
- Lê Đỗ Gia Vũ — QR decoding and face verification
- Trần Hải Nam — liveness and evaluation
- An Hoàng Anh — backend, rules and integration
- Lê Thế Phúc — project coordination and documentation

This is a source snapshot with a new README and a reduced file set. Original source attribution and the Apache License 2.0 are retained. See LICENSE.
