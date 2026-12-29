"""What a pipeline may use. A name that isn't here is refused (PRD 11.1).

Left out on purpose, besides everything that writes, runs JavaScript or looks at the server:
$getField and $setField reach fields whose names can't be checked; $rand and $sample give another
answer each time; $meta, $search and $geoNear need an index of their own kind. Everything listed
exists in MongoDB 8.0.
"""

from collections.abc import Mapping

# Named only for a clearer message. The allowlist already refuses them.
WRITING = frozenset({"$out", "$merge"})
JAVASCRIPT = frozenset({"$function", "$accumulator", "$where"})


def _names(text: str) -> frozenset[str]:
    return frozenset(text.split())


def _table(groups: Mapping[str, str]) -> dict[str, str]:
    return {name: result for result, names in groups.items() for name in names.split()}


# Expression operators by the type of what they give. "same" is the type of the first argument,
# "element" of what the first argument holds, "any" isn't known.
EXPRESSIONS = _table(
    {
        "double": (
            "$abs $add $avg $ceil $divide $exp $floor $ln $log $log10 $median $mod $multiply $pow"
            " $round $sqrt $stdDevPop $stdDevSamp $sum $toDecimal $toDouble $trunc"
        ),
        "int": (
            "$cmp $dateDiff $dayOfMonth $dayOfWeek $dayOfYear $hour $indexOfArray $indexOfCP"
            " $isoDayOfWeek $isoWeek $isoWeekYear $millisecond $minute $month $second $size"
            " $strLenCP $strcasecmp $toInt $toLong $week $year"
        ),
        "string": (
            "$concat $dateToString $ltrim $replaceAll $replaceOne $rtrim $substrCP $toLower"
            " $toString $toUpper $trim $type"
        ),
        "bool": (
            "$allElementsTrue $and $anyElementTrue $eq $gt $gte $in $isArray $isNumber $lt $lte"
            " $ne $not $or $regexMatch $setEquals $setIsSubset $toBool"
        ),
        "date": "$dateAdd $dateFromParts $dateFromString $dateSubtract $dateTrunc $toDate",
        "objectId": "$toObjectId",
        "same": (
            "$concatArrays $firstN $lastN $maxN $minN $reverseArray $setDifference"
            " $setIntersection $setUnion $slice $sortArray"
        ),
        "element": "$arrayElemAt $first $last $max $min",
        "any": (
            "$arrayToObject $convert $dateToParts $mergeObjects $objectToArray $percentile $range"
            " $regexFind $regexFindAll $split $subtract $zip"
        ),
    }
)

_DATE_PART = "date timezone"
_TRIM = "input chars"
_REGEX = "input regex options"
_REPLACE = "input find replacement"
_SOME = "input n"

# The arguments of operators that take them by name.
ARGUMENTS: dict[str, frozenset[str]] = {
    name: frozenset(arguments.split())
    for name, arguments in {
        **dict.fromkeys(
            _names(
                "$dayOfMonth $dayOfWeek $dayOfYear $hour $isoDayOfWeek $isoWeek $isoWeekYear"
                " $millisecond $minute $month $second $week $year"
            ),
            _DATE_PART,
        ),
        **dict.fromkeys(["$trim", "$ltrim", "$rtrim"], _TRIM),
        **dict.fromkeys(["$regexMatch", "$regexFind", "$regexFindAll"], _REGEX),
        **dict.fromkeys(["$replaceOne", "$replaceAll"], _REPLACE),
        **dict.fromkeys(["$firstN", "$lastN", "$maxN", "$minN"], _SOME),
        "$convert": "input to format onError onNull",
        "$dateAdd": "startDate unit amount timezone",
        "$dateSubtract": "startDate unit amount timezone",
        "$dateDiff": "startDate endDate unit timezone startOfWeek",
        "$dateFromParts": (
            "year month day hour minute second millisecond isoWeekYear isoWeek isoDayOfWeek"
            " timezone"
        ),
        "$dateFromString": "dateString format timezone onError onNull",
        "$dateToParts": "date timezone iso8601",
        "$dateToString": "date format timezone onNull",
        "$dateTrunc": "date unit binSize timezone startOfWeek",
        "$median": "input method",
        "$percentile": "input p method",
        "$sortArray": "input sortBy",
        "$zip": "inputs useLongestLength defaults",
    }.items()
}

COMPARISONS = frozenset({"$eq", "$ne", "$gt", "$gte", "$lt", "$lte", "$cmp"})

# In $match, after a field name.
FIELD_COMPARISONS = frozenset({"$eq", "$ne", "$gt", "$gte", "$lt", "$lte"})
FIELD_LISTS = frozenset({"$in", "$nin", "$all"})

# In $group, $bucket and $setWindowFields. The first ones add up or count what they are given.
ADDING = frozenset({"$sum", "$avg", "$stdDevPop", "$stdDevSamp"})
ACCUMULATORS = ADDING | _names(
    "$addToSet $bottom $bottomN $count $first $firstN $last $lastN $max $maxN"
    " $median $mergeObjects $min $minN $percentile $push $top $topN"
)
RANKS = frozenset({"$rank", "$denseRank", "$documentNumber"})
ORDERED = _names("$derivative $expMovingAvg $integral $linearFill $locf $shift")
WINDOW = (
    ACCUMULATORS
    | RANKS
    | _names(
        "$covariancePop $covarianceSamp $derivative $expMovingAvg $integral $linearFill"
        " $locf $shift"
    )
)
ACCUMULATOR_ARGUMENTS: dict[str, frozenset[str]] = {
    "$top": frozenset({"sortBy", "output"}),
    "$bottom": frozenset({"sortBy", "output"}),
    "$topN": frozenset({"n", "sortBy", "output"}),
    "$bottomN": frozenset({"n", "sortBy", "output"}),
    **{name: ARGUMENTS[name] for name in ("$firstN", "$lastN", "$maxN", "$minN")},
    "$median": ARGUMENTS["$median"],
    "$percentile": ARGUMENTS["$percentile"],
    "$shift": frozenset({"output", "by", "default"}),
    "$derivative": frozenset({"input", "unit"}),
    "$integral": frozenset({"input", "unit"}),
    "$expMovingAvg": frozenset({"input", "N", "alpha"}),
}
