#!/bin/bash
# Does every test of the twelve protocols notice a wrong program? Ends with an error if one does not.
#
#   tools/more_mistakes.sh yes        one mistake in every program of more_a.py
#   tools/more_mistakes.sh ears       one in the receivers of more_a.py that have two sides
#   tools/more_mistakes.sh cec        eleven in the program for HDMI-CEC, one check less each time
#   tools/more_mistakes.sh break      a damaged alphabet in every program of more_b.py
#
# Several names run one after the other, and no name means all. test/more_a_mistakes.py says which test has to
# fail with which mistake. A failure counts only if a judge or a comparison is the reason.
cd "$(dirname "$0")/.."
bad=0
for group in ${*:-yes ears cec break}; do
  case $group in
    yes | ears) WRONG=$group tools/more_a.sh | grep -E "\*\* more|WRONG=|NOT AS"; [ "${PIPESTATUS[0]}" = 0 ] || bad=1 ;;
    cec)
      while read -r mistake tests; do
        for name in $tests; do
          WRONG=$mistake tools/more_a.sh "$name" < /dev/null | grep -E "\*\* more|NOT AS" | sed "s/^ */$mistake: /"
          [ "${PIPESTATUS[0]}" = 0 ] || bad=1
        done
      done < <(python3 test/more_a_mistakes.py list) ;;
    break)
      rm -f test/results.xml
      BREAK=yes tools/more_b.sh > /dev/null 2>&1 && bad=1
      grep -E "\*\* more" build/more_b.log
      python3 test/more_a_mistakes.py test/results.xml BREAK || bad=1 ;;
    *) echo "there is no group $group"; bad=1 ;;
  esac
done
[ $bad = 0 ] && echo "Every mistake was found." || echo "NOT every mistake was found."
exit $bad
