package server

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"math"
	"math/rand"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

var (
	thinkBlockRe   = regexp.MustCompile(`(?is)<think>(.*?)</think>`)
	fencedJSONRe   = regexp.MustCompile("(?is)```(?:json)?\\s*(\\{.*?\\})\\s*```")
	trailingComma  = regexp.MustCompile(`,\s*([}\]])`)
	rankingLineRe  = regexp.MustCompile(`(?i)(?:RANKING|排序|排名)\s*[:：]\s*(.+)`)
	splitTokensRe  = regexp.MustCompile(`[>›,\n;→-]+`)
)

func StripReasoningBlocks(text string) (cleaned string, reasoning string) {
	if text == "" {
		return "", ""
	}
	matches := thinkBlockRe.FindAllStringSubmatch(text, -1)
	var parts []string
	for _, m := range matches {
		if len(m) > 1 && strings.TrimSpace(m[1]) != "" {
			parts = append(parts, strings.TrimSpace(m[1]))
		}
	}
	cleaned = strings.TrimSpace(thinkBlockRe.ReplaceAllString(text, ""))
	return cleaned, strings.Join(parts, "\n\n")
}

func AssignBlindAliases(seatIDs []string, sessionSeed string) map[string]string {
	n := len(seatIDs)
	if n > len(Aliases) {
		n = len(Aliases)
	}
	pool := make([]string, n)
	copy(pool, Aliases[:n])

	h := sha256.Sum256([]byte(sessionSeed))
	seed := int64(binary.BigEndian.Uint64(h[:8]))
	rng := rand.New(rand.NewSource(seed))
	rng.Shuffle(len(pool), func(i, j int) {
		pool[i], pool[j] = pool[j], pool[i]
	})

	out := make(map[string]string, n)
	for i := 0; i < n; i++ {
		out[seatIDs[i]] = pool[i]
	}
	return out
}

func ExtractJSONObject(text string) map[string]any {
	cleaned, _ := StripReasoningBlocks(text)
	if cleaned == "" {
		return nil
	}

	tryUnmarshal := func(raw string) map[string]any {
		for _, candidate := range []string{raw, trailingComma.ReplaceAllString(raw, "$1")} {
			var obj map[string]any
			if err := json.Unmarshal([]byte(candidate), &obj); err == nil && obj != nil {
				return obj
			}
		}
		return nil
	}

	fenced := fencedJSONRe.FindAllStringSubmatch(cleaned, -1)
	for i := len(fenced) - 1; i >= 0; i-- {
		if obj := tryUnmarshal(fenced[i][1]); obj != nil {
			return obj
		}
	}

	start := strings.Index(cleaned, "{")
	end := strings.LastIndex(cleaned, "}")
	if start != -1 && end > start {
		if obj := tryUnmarshal(cleaned[start : end+1]); obj != nil {
			return obj
		}
	}
	return nil
}

func clampScore(v any, def float64) float64 {
	var f float64
	switch val := v.(type) {
	case float64:
		f = val
	case int:
		f = float64(val)
	case string:
		parsed, err := strconv.ParseFloat(strings.TrimSpace(val), 64)
		if err != nil {
			return def
		}
		f = parsed
	default:
		return def
	}
	if f < 1.0 {
		f = 1.0
	}
	if f > 10.0 {
		f = 10.0
	}
	return math.Round(f*10) / 10
}

func NormalizeRanking(raw any, validAliases []string) []string {
	var tokens []string
	switch v := raw.(type) {
	case []any:
		for _, item := range v {
			tokens = append(tokens, asString(item))
		}
	case []string:
		tokens = append(tokens, v...)
	case string:
		tokens = splitTokensRe.Split(v, -1)
	}

	seen := map[string]bool{}
	var found []string
	for _, tok := range tokens {
		low := strings.ToLower(tok)
		for _, canonical := range validAliases {
			if !seen[canonical] && strings.Contains(low, strings.ToLower(canonical)) {
				seen[canonical] = true
				found = append(found, canonical)
			}
		}
	}
	for _, a := range validAliases {
		if !seen[a] {
			seen[a] = true
			found = append(found, a)
		}
	}
	return found
}

func asString(v any) string {
	if v == nil {
		return ""
	}
	if s, ok := v.(string); ok {
		return strings.TrimSpace(s)
	}
	b, _ := json.Marshal(v)
	return strings.Trim(string(b), `"`)
}

func ParsePeerReviewOutput(rawText string, validAliases []string) ([]PeerTargetCritique, []string) {
	obj := ExtractJSONObject(rawText)
	byAlias := map[string]PeerTargetCritique{}
	var ranking []string

	if obj != nil {
		rawEvals, ok := obj["evaluations"].([]any)
		if !ok {
			rawEvals, _ = obj["critiques"].([]any)
		}
		for _, item := range rawEvals {
			m, ok := item.(map[string]any)
			if !ok {
				continue
			}
			rawAlias := strings.ToLower(asString(m["alias"]) + " " + asString(m["target"]))
			matched := ""
			for _, a := range validAliases {
				if strings.Contains(rawAlias, strings.ToLower(a)) {
					matched = a
					break
				}
			}
			if matched == "" {
				continue
			}
			scMap, ok := m["scores"].(map[string]any)
			if !ok {
				scMap = m
			}
			merit := asString(m["merit"])
			if merit == "" {
				merit = asString(m["strength"])
			}
			flaw := asString(m["flaw"])
			if flaw == "" {
				flaw = asString(m["critique"])
			}
			byAlias[matched] = PeerTargetCritique{
				TargetAlias: matched,
				Scores: CriteriaScores{
					Logic:       clampScore(scMap["logic"], 7.5),
					Feasibility: clampScore(scMap["feasibility"], 7.5),
					RiskControl: clampScore(scMap["risk_control"], 7.5),
					Insight:     clampScore(scMap["insight"], 7.5),
				},
				Merit: merit,
				Flaw:  flaw,
			}
		}
		if rRaw, exists := obj["ranking"]; exists {
			ranking = NormalizeRanking(rRaw, validAliases)
		}
	}

	if len(ranking) == 0 {
		if m := rankingLineRe.FindStringSubmatch(rawText); len(m) > 1 {
			ranking = NormalizeRanking(m[1], validAliases)
		} else {
			ranking = NormalizeRanking(rawText, validAliases)
		}
	}

	n := len(validAliases)
	var ordered []PeerTargetCritique
	for pos, alias := range validAliases {
		if c, ok := byAlias[alias]; ok {
			ordered = append(ordered, c)
		} else {
			rankIdx := pos
			for ri, ra := range ranking {
				if ra == alias {
					rankIdx = ri
					break
				}
			}
			denom := float64(maxInt(1, n-1))
			derived := math.Round((8.8-(float64(rankIdx)/denom)*2.2)*10) / 10
			ordered = append(ordered, PeerTargetCritique{
				TargetAlias: alias,
				Scores:      CriteriaScores{Logic: derived, Feasibility: derived, RiskControl: derived, Insight: derived},
				Merit:       "思路比较清晰，给出了一定判断依据",
				Flaw:        "部分前提条件还需结合实际情况进一步核实",
			})
		}
	}
	return ordered, ranking
}

type ParsedRebuttal struct {
	StanceAction    string
	KeyRebuttal     string
	Concessions     string
	RefinedProposal string
	Confidence      int
}

func ParseRebuttalOutput(rawText string) ParsedRebuttal {
	cleaned, _ := StripReasoningBlocks(rawText)
	obj := ExtractJSONObject(cleaned)
	if obj != nil {
		action := strings.ToUpper(asString(obj["stance_action"]))
		if action != "DEFEND" && action != "INTEGRATE" && action != "PIVOT" {
			action = "INTEGRATE"
		}
		conf := int(clampScore(obj["confidence"], 8.2) * 10)
		if f, ok := obj["confidence"].(float64); ok {
			conf = int(f)
		}
		if conf < 10 {
			conf = 80
		}
		if conf > 99 {
			conf = 99
		}
		reb := asString(obj["key_rebuttal"])
		if reb == "" {
			reb = asString(obj["rebuttal"])
		}
		conc := asString(obj["concessions"])
		ref := asString(obj["refined_proposal"])
		if ref == "" {
			ref = cleaned
		}
		return ParsedRebuttal{
			StanceAction:    action,
			KeyRebuttal:     reb,
			Concessions:     conc,
			RefinedProposal: ref,
			Confidence:      conf,
		}
	}
	return ParsedRebuttal{
		StanceAction:    "INTEGRATE",
		KeyRebuttal:     "",
		Concessions:     "",
		RefinedProposal: cleaned,
		Confidence:      80,
	}
}

type ParsedVote struct {
	Ranking       []string
	ScoresByAlias map[string]CriteriaScores
	EndorsedAlias string
	Rationale     string
	Caveat        string
}

func ParseFinalVoteOutput(rawText string, validAliases []string) ParsedVote {
	cleaned, _ := StripReasoningBlocks(rawText)
	obj := ExtractJSONObject(cleaned)
	scoresByAlias := map[string]CriteriaScores{}

	if obj != nil {
		ranking := NormalizeRanking(obj["ranking"], validAliases)
		if rawScores, ok := obj["scores"].(map[string]any); ok {
			for k, v := range rawScores {
				scMap, ok := v.(map[string]any)
				if !ok {
					continue
				}
				for _, a := range validAliases {
					if strings.Contains(strings.ToLower(k), strings.ToLower(a)) {
						scoresByAlias[a] = CriteriaScores{
							Logic:       clampScore(scMap["logic"], 8.2),
							Feasibility: clampScore(scMap["feasibility"], 8.2),
							RiskControl: clampScore(scMap["risk_control"], 8.2),
							Insight:     clampScore(scMap["insight"], 8.2),
						}
					}
				}
			}
		}
		endorsedRaw := strings.ToLower(asString(obj["endorsed_alias"]))
		endorsed := ranking[0]
		for _, a := range validAliases {
			if strings.Contains(endorsedRaw, strings.ToLower(a)) {
				endorsed = a
				break
			}
		}
		return ParsedVote{
			Ranking:       ranking,
			ScoresByAlias: scoresByAlias,
			EndorsedAlias: endorsed,
			Rationale:     asString(obj["rationale"]),
			Caveat:        asString(obj["caveat"]),
		}
	}

	ranking := NormalizeRanking(cleaned, validAliases)
	rat := cleaned
	if len([]rune(rat)) > 200 {
		rat = string([]rune(rat)[:200])
	}
	return ParsedVote{
		Ranking:       ranking,
		ScoresByAlias: scoresByAlias,
		EndorsedAlias: ranking[0],
		Rationale:     rat,
	}
}

type LeaderboardRow struct {
	Alias               string         `json:"alias"`
	SeatID              string         `json:"seat_id"`
	DisplayName         string         `json:"display_name"`
	Model               string         `json:"model"`
	StanceName          string         `json:"stance_name"`
	BordaPoints         int            `json:"borda_points"`
	BordaNormalized     float64        `json:"borda_normalized"`
	AverageRank         float64        `json:"average_rank"`
	FirstPlaceVotes     int            `json:"first_place_votes"`
	ExternalReviewCount int            `json:"external_review_count,omitempty"`
	Criteria            CriteriaScores `json:"criteria"`
	CompositeScore      float64        `json:"composite_score"`
}

type Scoreboard struct {
	Leaderboard    []LeaderboardRow `json:"leaderboard"`
	KendallsW      float64          `json:"kendalls_w"`
	ConsensusIndex int              `json:"consensus_index"`
	ConsensusLabel string           `json:"consensus_label"`
	VoterCount     int              `json:"voter_count"`
	BlindMode      string           `json:"blind_mode,omitempty"`
}

func ComputeConsensusScoreboard(
	aliases []string,
	aliasToSeat map[string]SeatConfig,
	rankings [][]string,
	criteriaMaps []map[string]CriteriaScores,
) Scoreboard {
	return ComputeConsensusScoreboardWithOptions(aliases, aliasToSeat, rankings, criteriaMaps, nil, false)
}

func ComputeConsensusScoreboardWithOptions(
	aliases []string,
	aliasToSeat map[string]SeatConfig,
	rankings [][]string,
	criteriaMaps []map[string]CriteriaScores,
	voterAliases []string,
	excludeSelf bool,
) Scoreboard {
	n := len(aliases)
	m := len(rankings)
	if n == 0 {
		return Scoreboard{Leaderboard: []LeaderboardRow{}, ConsensusLabel: "无数据", BlindMode: "full"}
	}

	doExcludeSelf := excludeSelf && len(voterAliases) > 0 && n >= 2
	borda := map[string]int{}
	normBordaSums := map[string]float64{}
	rankSums := map[string]float64{}
	rankCounts := map[string]int{}
	firstVotes := map[string]int{}
	firstEligible := map[string]int{}
	usedPartial := false

	for bIdx, rList := range rankings {
		selfAlias := ""
		if doExcludeSelf && bIdx < len(voterAliases) {
			selfAlias = voterAliases[bIdx]
		}
		var eligible []string
		if selfAlias != "" {
			for _, a := range aliases {
				if a != selfAlias {
					eligible = append(eligible, a)
				}
			}
		} else {
			eligible = aliases
		}
		if len(eligible) == 0 {
			continue
		}
		if len(eligible) < n {
			usedPartial = true
		}
		k := len(eligible)
		norm := NormalizeRanking(rList, eligible)
		for idx, a := range norm {
			rankSums[a] += float64(idx + 1)
			rankCounts[a]++
			borda[a] += k - idx
			if k > 1 {
				normBordaSums[a] += float64(k-1-idx) / float64(k-1)
			} else {
				normBordaSums[a] += 0.5
			}
			if k >= 2 {
				firstEligible[a]++
				if idx == 0 {
					firstVotes[a]++
				}
			}
		}
	}

	kendallsW := 1.0
	if m >= 2 && n >= 2 {
		if !usedPartial {
			rBar := float64(m) * float64(n+1) / 2.0
			sVal := 0.0
			for _, a := range aliases {
				diff := rankSums[a] - rBar
				sVal += diff * diff
			}
			denom := float64(m*m) * float64(n*n*n-n)
			if denom > 0 {
				kendallsW = math.Max(0, math.Min(1, (12.0*sVal)/denom))
				kendallsW = math.Round(kendallsW*1000) / 1000
			}
		} else if n >= 3 {
			meanRanks := make([]float64, n)
			grandMean := 0.0
			for i, a := range aliases {
				if rankCounts[a] > 0 {
					meanRanks[i] = rankSums[a] / float64(rankCounts[a])
				} else {
					meanRanks[i] = float64(n) / 2.0
				}
				grandMean += meanRanks[i]
			}
			grandMean /= float64(n)
			sVal := 0.0
			for _, r := range meanRanks {
				d := r - grandMean
				sVal += d * d
			}
			sMax := float64(n*(n+1)*(n-2)*(n-2)) / float64(12*(n-1))
			if sMax > 0 {
				kendallsW = math.Max(0, math.Min(1, sVal/sMax))
				kendallsW = math.Round(kendallsW*1000) / 1000
			}
		} else {
			kendallsW = 0.5
		}
	}

	rows := make([]LeaderboardRow, 0, n)
	for _, a := range aliases {
		seat := aliasToSeat[a]
		rc := rankCounts[a]
		avgRank := float64(n)
		bordaNorm := 50.0
		if rc > 0 {
			avgRank = math.Round((rankSums[a]/float64(rc))*100) / 100
			bordaNorm = math.Round((normBordaSums[a]/float64(rc))*1000) / 10
		}

		var sumL, sumF, sumR, sumI float64
		cnt := 0
		for bIdx, cmap := range criteriaMaps {
			if doExcludeSelf && bIdx < len(voterAliases) && voterAliases[bIdx] == a {
				continue
			}
			if sc, ok := cmap[a]; ok {
				sumL += sc.Logic
				sumF += sc.Feasibility
				sumR += sc.RiskControl
				sumI += sc.Insight
				cnt++
			}
		}
		avgL, avgF, avgR, avgI := 8.0, 8.0, 8.0, 8.0
		if cnt > 0 {
			avgL = math.Round((sumL/float64(cnt))*100) / 100
			avgF = math.Round((sumF/float64(cnt))*100) / 100
			avgR = math.Round((sumR/float64(cnt))*100) / 100
			avgI = math.Round((sumI/float64(cnt))*100) / 100
		}
		weighted := math.Round((avgL*0.30+avgF*0.30+avgR*0.25+avgI*0.15)*100) / 100
		composite := math.Round((bordaNorm*0.55+(weighted*10.0)*0.45)*10) / 10
		if usedPartial && n == 2 {
			composite = math.Round((weighted*10.0)*10) / 10
		}

		rows = append(rows, LeaderboardRow{
			Alias:               a,
			SeatID:              seat.SeatID,
			DisplayName:         seat.DisplayName,
			Model:               seat.EffectiveModel,
			StanceName:          seat.StanceName,
			BordaPoints:         borda[a],
			BordaNormalized:     bordaNorm,
			AverageRank:         avgRank,
			FirstPlaceVotes:     firstVotes[a],
			ExternalReviewCount: rc,
			Criteria: CriteriaScores{
				Logic: avgL, Feasibility: avgF, RiskControl: avgR, Insight: avgI, Weighted: weighted,
			},
			CompositeScore: composite,
		})
	}

	sort.Slice(rows, func(i, j int) bool {
		if rows[i].CompositeScore != rows[j].CompositeScore {
			return rows[i].CompositeScore > rows[j].CompositeScore
		}
		if rows[i].AverageRank != rows[j].AverageRank {
			return rows[i].AverageRank < rows[j].AverageRank
		}
		return rows[i].BordaPoints > rows[j].BordaPoints
	})

	topShare := 0.0
	if len(rows) > 0 {
		denom := firstEligible[rows[0].Alias]
		if denom <= 0 {
			denom = maxInt(1, m)
		}
		topShare = float64(rows[0].FirstPlaceVotes) / float64(denom)
	}
	consensusIdx := int(math.Round((kendallsW*0.60 + topShare*0.40) * 100))

	label := "深度胶着 (High Divergence)"
	switch {
	case consensusIdx >= 80:
		label = "高度共识 (Strong Convergence)"
	case consensusIdx >= 60:
		label = "多数共识 (Majority Alignment)"
	case consensusIdx >= 40:
		label = "良性分歧 (Productive Tension)"
	}

	blindMode := "full"
	if usedPartial {
		blindMode = "leave_one_out"
	}

	return Scoreboard{
		Leaderboard:    rows,
		KendallsW:      kendallsW,
		ConsensusIndex: consensusIdx,
		ConsensusLabel: label,
		VoterCount:     m,
		BlindMode:      blindMode,
	}
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}
