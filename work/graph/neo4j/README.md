# Neo4j 개발환경

적재 명령은 `../README.md`에 있습니다.

| 파일 | 내용 |
|---|---|
| `docker-compose.yml` | Neo4j 5.26 Community 컨테이너 설정 |
| `docker-compose.test.yml` | 통합 테스트 전용 컨테이너 (포트 7688, 데이터 저장 안 함) |
| `.env` | 접속 정보(비밀번호). 공유 금지 |
| `.env.example` | `.env` 양식 |

## 켜고 끄기 (이 폴더에서 PowerShell 실행, Docker Desktop이 켜져 있어야 함)

```powershell
docker compose up -d      # 켜기
docker compose ps         # 상태 확인 (healthy면 정상)
docker compose stop       # 끄기 (데이터 유지)
```

`docker compose down -v`는 저장된 그래프까지 완전히 지우므로 처음부터 다시 만들 때만 씁니다.

## 웹 화면 접속

http://localhost:7474 → Connect URL `neo4j://localhost:7687`, 사용자와 비밀번호는 `.env`의 값.

## 알아둘 점

- 데이터는 OneDrive가 아니라 이 PC의 Docker 볼륨(`marketripple-graph_neo4j_data`)에 있습니다. 다른 PC에서는 컨테이너를 켠 뒤 다시 적재해야 합니다.
- 비밀번호는 볼륨이 처음 만들어질 때만 적용됩니다. 나중에 `.env`만 바꿔도 DB 비밀번호는 바뀌지 않습니다.
