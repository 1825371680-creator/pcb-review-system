import cv2
import numpy as np


def upload_pair(client, template, test):
    files = {name: (name + ".png", cv2.imencode(".png", image)[1].tobytes(), "image/png")
             for name, image in (("template", template), ("test", test))}
    response = client.post("/api/tasks", files=files)
    assert response.status_code == 201, response.text
    return response.json()


def decode(response):
    assert response.status_code == 200
    return cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_UNCHANGED)


def test_unfiltered_pixels_survive_without_candidates(real_client):
    template = np.full((96, 128), 230, np.uint8)
    template[16:80, 16:45] = 15
    test = template.copy()
    test[42, 44] += 1
    test[43, 45] -= 64
    task = upload_pair(real_client, template, test)
    assert task["status"] == "no_candidate"
    base = "/api/tasks/" + task["task_id"] + "/comparison/"
    np.testing.assert_array_equal(decode(real_client.get(base + "template.png")), template)
    url = base + "difference.png"
    response = real_client.get(url)
    pixels = decode(response)
    assert response.headers["x-changed-pixels"] == "2"
    assert int(response.headers["x-compared-pixels"]) == template.size
    assert tuple(pixels[42, 44]) == (79, 77, 255, 255)
    assert tuple(pixels[43, 45]) == (255, 119, 22, 255)
    assert np.count_nonzero(pixels[:, :, 3]) == 2
    assert real_client.get(url, params={"min_delta": 64}).headers["x-changed-pixels"] == "1"
    assert real_client.get(url, params={"min_delta": 65}).headers["x-changed-pixels"] == "0"
    assert real_client.get(url, params={"expected_round": 2}).status_code == 409
    assert real_client.get(url, params={"min_delta": 0}).status_code == 422


def test_registration_padding_is_transparent(real_client):
    rng = np.random.default_rng(42)
    template = rng.integers(60, 220, (128, 192), dtype=np.uint8)
    test = cv2.warpAffine(template, np.float32([[1, 0, 3.5], [0, 1, 0]]), (192, 128))
    task = upload_pair(real_client, template, test)
    assert task["status"] in {"ok", "no_candidate"}
    matrix = np.array(task["registration"]["matrix"])
    assert matrix[0, 2] < -2
    support = cv2.warpAffine(np.ones(template.shape, np.float32), matrix, (192, 128))
    response = real_client.get(f"/api/tasks/{task['task_id']}/comparison/difference.png")
    pixels = decode(response)
    assert np.any(support < 1)
    assert not np.any(pixels[support < 1, 3])
    assert int(response.headers["x-compared-pixels"]) == np.count_nonzero(support == 1)
