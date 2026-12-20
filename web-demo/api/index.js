// Adaptador para Vercel: reenvía cada petición al mismo Worker (src/worker.js).
import worker from "../src/worker.js";

export default {
  fetch(request) {
    return worker.fetch(request, {});
  },
};
