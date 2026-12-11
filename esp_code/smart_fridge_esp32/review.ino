// ================= AI RESULT REVIEW: confirm a photo from the fridge screen =================
// After a photo is sent, the AI (laptop worker) writes a row in food_inventory_logs with the same file name.
// The screen waits for that row, shows the result, lets the user change it by touch, and then saves a
// confirmation row exactly like the app does (confirmIntake / confirmTakeOut in supabase_food_repository.dart).
// The app then shows the food directly; the user can still discard it in the app.
// The same screens are used for old photos from the pending list.

#define RV_NONE     0
#define RV_WAITING  1   // waiting for the AI result
#define RV_EDIT     2   // put food in: change date / place / quantity, then save
#define RV_TAKEOUT  3   // take food out: pick which food, how many, then remove
uint8_t rvMode = RV_NONE;

const char* UNIT_NAMES[7]   = {"pcs", "kg", "g", "L", "ml", "packs", "bottles"};
const float UNIT_STEP[7]    = {1, 0.5f, 50, 0.5f, 50, 1, 1};
const char* PLACE_KEYS[3]   = {"refrigerator", "freezer", "deepFridge"};   // app StorageLocation names
const char* PLACE_LABELS[3] = {"Refrigerator", "Freezer", "Deep Fridge"};

struct Review {
  int32_t reqId;
  char    filename[48];
  bool    isInput, hasFood;
  char    name[56];        // AI name, exactly as stored
  char    category[24];
  char    userId[48];
  int     confidence;      // 0..100, -1 unknown
  int     freshness;       // 0..100, -1 unknown
  int32_t expDay;          // local day number
  uint8_t place;           // 0 fridge, 1 freezer, 2 deep fridge
  float   qty;
  uint8_t unit;            // index in UNIT_NAMES
  int     opt[4];          // take out: matching foods (index in foodList)
  int     optCount, sel;
  bool    autoSave;        // save by itself when the countdown ends
  bool    discardArmed;    // DISCARD was tapped once: the next tap really discards
  bool    fromList;        // opened from the pending list (old photo): never saves by itself
} rv;

char     rvWaitName[48];
uint32_t rvWaitStart = 0, rvLastPoll = 0, rvDeadline = 0;
const uint32_t AI_WAIT_MS = 60000, AI_POLL_MS = 2500, AUTOSAVE_MS = 15000;

bool reviewBusy() { return rvMode != RV_NONE; }
uint32_t reviewSecondsLeft() { int32_t l = (int32_t)(rvDeadline - millis()); return l > 0 ? (l + 999) / 1000 : 0; }
void reviewTouched() { rvDeadline = millis() + AUTOSAVE_MS; }   // any touch restarts the countdown

void startAiWait(const char* filename, bool isInput) {
  rv.fromList = false;
  strncpy(rvWaitName, filename, sizeof(rvWaitName) - 1); rvWaitName[sizeof(rvWaitName) - 1] = 0;
  rv.isInput = isInput;
  rvMode = RV_WAITING;
  rvWaitStart = millis();
  rvLastPoll = 0;
  Serial.printf("[REVIEW] waiting for the AI result of %s\n", rvWaitName);
  uiShowAiWait(isInput);
}

// Leave the review (the photo stays pending unless it was saved).
void reviewClose() {
  rvMode = RV_NONE;
  requestFridgeRefreshSoon();
  showFridgePrompt();
}

// Cancel quietly (a button was pressed: another screen takes over).
void reviewCancel() { rvMode = RV_NONE; }

static void requestFilter(JsonDocument& f) {
  f[0]["id"] = true; f[0]["filename"] = true; f[0]["action_type"] = true; f[0]["item_count"] = true;
  f[0]["has_food"] = true; f[0]["notes"] = true;
  JsonObject it = f[0]["detected_items"].add<JsonObject>();
  it["name"] = true; it["category"] = true; it["confidence"] = true; it["freshness_score"] = true;
  it["expiry_date"] = true; it["quantity"] = true; it["unit"] = true; it["user_id"] = true; it["storage_location"] = true;
}

// Rank the food in the fridge by how well it matches the AI name (for take out).
static void matchOptions() {
  char ai[56];
  lowerCopy(ai, sizeof(ai), rv.name);
  char first[24] = "";
  { int k = 0; while (ai[k] && ai[k] != ' ' && ai[k] != '(' && k < 23) { first[k] = ai[k]; k++; } first[k] = 0; }
  int score[MAX_FOOD];
  for (int i = 0; i < foodCount; i++) {
    const char* key = foodList[i].key;
    int s = 0;
    if (ai[0] && strcmp(key, ai) == 0) s = 3;
    else if (ai[0] && (strstr(key, ai) || strstr(ai, key))) s = 2;
    else if (strlen(first) >= 3 && strstr(key, first)) s = 1;
    score[i] = s;
  }
  int order[MAX_FOOD];
  for (int i = 0; i < foodCount; i++) order[i] = i;
  for (int a = 1; a < foodCount; a++)   // best match first; same score keeps the soonest-expiry order
    for (int b = a; b > 0 && score[order[b]] > score[order[b - 1]]; b--) { int t = order[b]; order[b] = order[b - 1]; order[b - 1] = t; }
  rv.optCount = foodCount < 4 ? foodCount : 4;
  for (int i = 0; i < rv.optCount; i++) rv.opt[i] = order[i];
  rv.sel = 0;
  rv.autoSave = rv.optCount > 0 && score[order[0]] >= 2;   // only auto-remove when the match is clear
  rv.qty = 1;
}

static void loadReviewFromRow(JsonObject row) {
  rv.reqId = row["id"] | 0;
  const char* fn = row["filename"] | "";
  strncpy(rv.filename, fn, sizeof(rv.filename) - 1); rv.filename[sizeof(rv.filename) - 1] = 0;
  const char* act = row["action_type"] | "input";
  rv.isInput = strcmp(act, "input") == 0 || strncmp(fn, "input_", 6) == 0;
  rv.hasFood = row["has_food"] | true;
  JsonArray items = row["detected_items"].as<JsonArray>();
  JsonObject it = items.size() > 0 ? items[0].as<JsonObject>() : JsonObject();
  const char* nm = it["name"] | "";
  strncpy(rv.name, nm, sizeof(rv.name) - 1); rv.name[sizeof(rv.name) - 1] = 0;
  const char* cat = it["category"] | "General";
  strncpy(rv.category, cat, sizeof(rv.category) - 1); rv.category[sizeof(rv.category) - 1] = 0;
  float conf = it["confidence"] | -1.0f;
  rv.confidence = conf < 0 ? -1 : (int)lroundf(conf <= 1.0f ? conf * 100 : conf);
  rv.freshness = it["freshness_score"] | -1;
  int32_t today = todayLocalDay();
  rv.expDay = parseLocalDay(it["expiry_date"] | (const char*)nullptr);
  // no date, or the AI date is already past (it guessed from the photo day): use a week from today, like the app
  if (rv.expDay == INT32_MIN || (today != INT32_MIN && rv.expDay < today)) rv.expDay = today + 7;
  float q = it["quantity"] | (row["item_count"] | 1.0f);
  rv.qty = q > 0 ? q : 1;
  rv.unit = 0;
  const char* u = it["unit"] | "pcs";
  for (int i = 0; i < 7; i++) if (strcasecmp(u, UNIT_NAMES[i]) == 0) rv.unit = i;
  rv.place = 0;
  const char* loc = it["storage_location"] | "";
  for (int i = 0; i < 3; i++) if (strcmp(loc, PLACE_KEYS[i]) == 0) rv.place = i;
  // whose food: the AI row's user (from the item or "[uid:...]" in the notes), else the fridge owner
  const char* uid = it["user_id"] | "";
  rv.userId[0] = 0;
  if (uid[0]) { strncpy(rv.userId, uid, sizeof(rv.userId) - 1); rv.userId[sizeof(rv.userId) - 1] = 0; }
  else {
    const char* notes = row["notes"] | "";
    const char* p = strstr(notes, "[uid:");
    if (p) { p += 5; int k = 0; while (p[k] && p[k] != ']' && k < (int)sizeof(rv.userId) - 1) { rv.userId[k] = p[k]; k++; } rv.userId[k] = 0; }
  }
#ifdef SECRET_FRIDGE_OWNER_UID
  if (!rv.userId[0]) { strncpy(rv.userId, SECRET_FRIDGE_OWNER_UID, sizeof(rv.userId) - 1); rv.userId[sizeof(rv.userId) - 1] = 0; }
#endif
  rv.optCount = 0; rv.sel = 0;
  rv.autoSave = rv.hasFood && rv.name[0];
  rv.discardArmed = false;
}

// Show the result screen for the loaded request.
static void reviewOpen() {
  if (rv.isInput && (!rv.hasFood || !rv.name[0])) {
    uiShowStatus(1, "No food found", "Nothing was saved. Try another photo");
    delay(2500);
    reviewClose();
    return;
  }
  if (!rv.isInput) matchOptions();
  if (rv.fromList) rv.autoSave = false;   // old photo: wait for SAVE / REMOVE
  rvMode = rv.isInput ? RV_EDIT : RV_TAKEOUT;
  rvDeadline = millis() + AUTOSAVE_MS;
  Serial.printf("[REVIEW] request #%ld %s: %s\n", (long)rv.reqId, rv.isInput ? "input" : "output", rv.name);
  uiShowReview();
}

// Open an old photo from the pending list.
void openPendingRequest(int32_t id) {
  uiShowStatus(3, "Loading", "Getting the AI result");
  JsonDocument filter; requestFilter(filter);
  JsonDocument doc;
  char q[200];
  snprintf(q, sizeof(q), "food_inventory_logs?select=id,filename,action_type,item_count,has_food,notes,detected_items&id=eq.%ld", (long)id);
  int code = supabaseGetJson(q, doc, filter);
  if (code != 200 || doc.as<JsonArray>().size() == 0) {
    uiShowStatus(2, "Could not load it", "Check Wi-Fi and try again");
    delay(2000);
    uiShowPending(0);
    return;
  }
  loadReviewFromRow(doc[0].as<JsonObject>());
  rv.fromList = true;
  reviewOpen();
}

static void dayToIso(int32_t day, char* out, size_t n) {
  time_t t = (time_t)day * 86400; struct tm tmv; gmtime_r(&t, &tmv);
  snprintf(out, n, "%04d-%02d-%02dT00:00:00.000", tmv.tm_year + 1900, tmv.tm_mon + 1, tmv.tm_mday);
}

static String safeFileName(const char* name) {   // like the app: lower case, spaces -> "_"
  String s;
  for (int i = 0; name[i]; i++) { char c = tolower((unsigned char)name[i]); s += (c == ' ' || c == '\t') ? '_' : c; }
  return s;
}

static unsigned long long epochMs() {
  struct timeval tv; gettimeofday(&tv, nullptr);
  return (unsigned long long)tv.tv_sec * 1000ULL + tv.tv_usec / 1000;
}

// Save the confirmation row. Returns true when Supabase accepted it.
static bool reviewSave() {
  JsonDocument b;
  char ref[16]; snprintf(ref, sizeof(ref), "%ld", (long)rv.reqId);
  char fname[160];
  char notes[200];
  if (rv.isInput) {
    snprintf(fname, sizeof(fname), "app_in_%llu_%s.jpg", epochMs(), safeFileName(rv.name).c_str());
    b["filename"] = fname;
    b["action_type"] = "input";
    b["has_food"] = true;
    b["item_count"] = rv.qty >= 1 ? (int)rv.qty : 1;
    JsonObject it = b["detected_items"].add<JsonObject>();
    it["name"] = rv.name;
    if (rv.userId[0]) it["user_id"] = rv.userId;
    it["category"] = rv.category;
    it["storage_location"] = PLACE_KEYS[rv.place];
    it["location"] = PLACE_LABELS[rv.place];
    char exp[32]; dayToIso(rv.expDay, exp, sizeof(exp));
    it["expiry_date"] = exp;
    struct tm t; char now[32] = "";
    if (getLocalTime(&t, 0)) snprintf(now, sizeof(now), "%04d-%02d-%02dT%02d:%02d:%02d.000", t.tm_year + 1900, t.tm_mon + 1, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec);
    it["purchase_date"] = now;
    it["unit"] = UNIT_NAMES[rv.unit];
    it["quantity"] = rv.qty;
    it["source_request_id"] = ref;
    it["source_filename"] = rv.filename;
    it["photo_filename"] = rv.filename;
    it["image_url"] = String(SUPABASE_URL) + "/storage/v1/object/public/" + STORAGE_BUCKET + "/" + rv.filename;
    snprintf(notes, sizeof(notes), "Confirmed on the fridge screen for request #%ld (%s) [uid:%s]", (long)rv.reqId, rv.filename, rv.userId);
  } else {
    const FoodEntry& f = foodList[rv.opt[rv.sel]];
    snprintf(fname, sizeof(fname), "app_out_%llu_%s.jpg", epochMs(), safeFileName(f.raw).c_str());
    b["filename"] = fname;
    b["action_type"] = "output";
    b["has_food"] = true;
    b["item_count"] = rv.qty >= 1 ? (int)rv.qty : 1;
    JsonObject it = b["detected_items"].add<JsonObject>();
    it["name"] = f.raw;
    if (rv.userId[0]) it["user_id"] = rv.userId;
    it["category"] = "General";
    it["source_request_id"] = ref;
    it["source_filename"] = rv.filename;
    snprintf(notes, sizeof(notes), "Confirmed takeout on the fridge screen for request #%ld (%s) [uid:%s]", (long)rv.reqId, rv.filename, rv.userId);
  }
  b["notes"] = notes;
  String body;
  serializeJson(b, body);
  int code = supabaseInsertLog(body);
  Serial.printf("[REVIEW] save request #%ld -> HTTP %d\n", (long)rv.reqId, code);
  return code == 201 || code == 200;
}

// DISCARD: the photo is wrong / not food. Writes a row that only points at the photo (has_food = false),
// so the app and the screen stop listing it as pending. Nothing is added to or removed from the fridge.
static bool reviewDiscardSave() {
  JsonDocument b;
  char ref[16]; snprintf(ref, sizeof(ref), "%ld", (long)rv.reqId);
  char fname[64];
  snprintf(fname, sizeof(fname), "%s_%llu_discarded.jpg", rv.isInput ? "app_in" : "app_out", epochMs());
  b["filename"] = fname;
  b["action_type"] = rv.isInput ? "input" : "output";
  b["has_food"] = false;
  b["item_count"] = 0;
  JsonObject it = b["detected_items"].add<JsonObject>();
  it["source_request_id"] = ref;
  it["source_filename"] = rv.filename;
  if (rv.userId[0]) it["user_id"] = rv.userId;
  char notes[200];
  snprintf(notes, sizeof(notes), "Discarded on the fridge screen for request #%ld (%s) [uid:%s]", (long)rv.reqId, rv.filename, rv.userId);
  b["notes"] = notes;
  String body;
  serializeJson(b, body);
  int code = supabaseInsertLog(body);
  Serial.printf("[REVIEW] discard request #%ld -> HTTP %d\n", (long)rv.reqId, code);
  return code == 201 || code == 200;
}

void reviewDiscard() {
  if (rvMode != RV_EDIT && rvMode != RV_TAKEOUT) return;
  uiShowStatus(3, "Discarding", "Removing the photo from the list");
  if (reviewDiscardSave()) {
    soundPositiveUpload();
    uiShowStatus(0, "Photo discarded", "Nothing was added or removed");
  } else {
    soundNegativeUpload();
    uiShowStatus(2, "Could not discard", "It stays in the pending list");
  }
  delay(2000);
  reviewClose();
}

// SAVE / REMOVE pressed, or the countdown ended.
void reviewConfirm() {
  if (rvMode != RV_EDIT && rvMode != RV_TAKEOUT) return;
  if (!rv.isInput && rv.optCount == 0) return;
  uiShowStatus(3, "Saving", "Sending it to the app");
  if (reviewSave()) {
    soundPositiveUpload();
    uiShowSaved();
    delay(2500);
  } else {
    soundNegativeUpload();
    uiShowStatus(2, "Could not save", "It stays in the pending list");
    delay(2500);
  }
  reviewClose();
}

// called from loop()
void reviewLoop(uint32_t now) {
  if (rvMode == RV_WAITING) {
    uiAiWaitTick((now - rvWaitStart) / 1000);
    if (now - rvWaitStart > AI_WAIT_MS) {
      uiShowStatus(1, "AI did not answer", "The photo is in the pending list");
      Serial.println("[REVIEW] no AI result in time (is the AI worker running on the laptop?)");
      delay(2500);
      reviewClose();
      return;
    }
    if (rvLastPoll != 0 && now - rvLastPoll < AI_POLL_MS) return;
    rvLastPoll = now;
    JsonDocument filter; requestFilter(filter);
    JsonDocument doc;
    char q[220];
    snprintf(q, sizeof(q), "food_inventory_logs?select=id,filename,action_type,item_count,has_food,notes,detected_items&filename=eq.%s&limit=1", rvWaitName);
    int code = supabaseGetJson(q, doc, filter);
    if (code == 200 && doc.as<JsonArray>().size() > 0) {
      loadReviewFromRow(doc[0].as<JsonObject>());
      reviewOpen();
    }
    return;
  }
  if (rvMode == RV_EDIT || rvMode == RV_TAKEOUT) {
    uiReviewTick();
    if (rv.autoSave && !uiUnitListOpen() && (int32_t)(now - rvDeadline) >= 0) reviewConfirm();
  }
}
