#!/bin/sh
set -eu
case "$2" in
    1024)  steps=1023; stages=10; buf=2400; data=204600; bf=104000 ;;
    65536) steps=65535; stages=16; buf=460800; data=13107000; bf=6963200 ;;
    *) exit 1 ;;
esac

timing=$("$1" timing)
report=$("$1" report)
printf '%s\n' "$timing" | awk -v tail="stalls=0 stall_cyc=0 tw=0 buf=$buf dl=$data ds=$data bf=$bf" '
    NR != 1 || !/^ntt cycles=[1-9][0-9]* / {exit 1}
    {sub(/^ntt cycles=[0-9]+ /, ""); if ($0 != tail) exit 1}
'
printf '%s\n' "$report" | awk -v steps="$steps" -v stages="$stages" \
    -v tail="  traffic tw=0(buf $buf) dl=$data ds=$data bf=$bf" '
    NR == 1 {if ($0 != "== ntt: " steps " steps ==") exit 1; next}
    NR <= stages+1 {
        if ($0 !~ ("^  s=" sprintf("%2d", NR-1) " : [0-9]+ cyc$")) exit 1
        next
    }
    $0 != tail {exit 1}
    END {if (NR != stages+2) exit 1}
'
echo "N=$2: timing and report formats verified"
