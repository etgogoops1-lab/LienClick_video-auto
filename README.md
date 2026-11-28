# 라인클릭 광고 영상 자동 생성 (클라우드)

상품 폴더 → 장면 계획 → 장면 이미지(OpenAI) → 대표님 확인 → 영상(Kling 3.0, Higgsfield) → 검수 → 32초 편집 → Drive 저장.
돈이 드는 생성은 비용 조회와 대표님 승인 뒤에만 한다.

- 설계: [docs/설계.md](docs/설계.md)
- 막힌 것·할 일: [docs/할일.md](docs/할일.md)
- 규칙 수치: [config/rules.json](config/rules.json) (계정 스킬 fashion-ad-video v9)

## 준비
```bash
apt-get install -y fonts-nanum
pip install -r requirements.txt
python3 scripts/check_env.py
```
OpenAI 키는 클라우드 환경 설정의 **네트워크 비밀값**(api.openai.com, 헤더 Authorization, 접두어 Bearer)에 넣는다. 프록시가 요청에 키를 넣어 주므로 환경변수는 없어도 된다. 스크립트는 키가 통하는지만 확인하고 값은 출력하지 않는다.

## 순서
```bash
python3 scripts/plan.py init jobs/하의2 --code <품번> --name "<상품명>" --hair 중단발
python3 scripts/plan.py check jobs/하의2/plan.json
python3 scripts/gen_images.py jobs/하의2/plan.json             # 비용 계획만
python3 scripts/gen_images.py jobs/하의2/plan.json --approve   # 승인 뒤
python3 scripts/board.py jobs/하의2
python3 scripts/board.py jobs/하의2 --pick 1:2,2:1,3:2,4:1
python3 scripts/kling_requests.py jobs/하의2 --upload-list
python3 scripts/kling_requests.py jobs/하의2
python3 scripts/frames.py jobs/하의2
python3 scripts/edit.py jobs/하의2 --music jobs/하의2/refs/music.mp3 --logo jobs/하의2/refs/logo.png
```

## 시험
```bash
bash tests/selftest.sh
```
