# Violin plot with an overlaid box plot of the latency from relay on to
# Keyboard.press(), per number of keys pressed.
#
#   gnuplot -c tools/plot_latency.gp FILE.csv             one run or merged file
#   gnuplot -c tools/plot_latency.gp FILE1.csv FILE2.csv  two, side by side
#
# Writes <FILE>_press.pdf and .png next to the CSV. For two files the name is
# <FILE1>_vs_<FILE2>_press, without the second "latency_". Only rows with status
# "ok" are used. In the legend, a file name ending in "_A" means that only coil A
# was driven.
#
# Violins: Gaussian kernel density (gnuplot's default bandwidth), cut at the
# smallest and largest sample. Every violin is scaled to the same maximum width:
# the width shows the shape within one violin, not amounts between them.
# Boxes: quartiles and median; whiskers reach the smallest and largest sample.

if (ARGC < 1 || ARGC > 2) {
  print "usage: gnuplot -c tools/plot_latency.gp FILE.csv [FILE2.csv]"
  exit status 1
}
F = ARGC           # number of files

Y_MAX = 100        # ms; raised in steps of 20 if a sample does not fit
BOX_WIDTH = 0.09
VIOLIN_WIDTH = F == 1 ? 0.7 : 0.36
x(f, k) = F == 1 ? k : k + (f == 1 ? -0.2 : 0.2)

array CSV[2] = [ARG1, ARG2]
stem(path) = path[1:strlen(path)-4]
coils(path) = stem(path)[strlen(path)-5:] eq "_A" ? "Coil A only" : "Coils A and B"

base = stem(ARG1)
if (F == 2) {
  second = stem(ARG2)
  while (strstrt(second, "/") > 0) { second = second[strstrt(second, "/")+1:] }
  if (second[1:8] eq "latency_") { second = second[9:] }
  base = base . "_vs_" . second
}
base = base . "_press"

ms(k) = (column("keys") == k && strcol("status") eq "ok") ? column("press_us") / 1000.0 : NaN

# Entry i holds file f, key count k.
i(f, k) = (f - 1) * 5 + k
array X[5*F]; array N[5*F]
array LO[5*F]; array Q1[5*F]; array MED[5*F]; array Q3[5*F]; array HI[5*F]
set datafile separator comma
set datafile columnheaders
set datafile missing NaN  # Skip other rows; a plain NaN would split the density curve.
do for [f=1:F] {
  print CSV[f]
  do for [k=1:5] {
    stats CSV[f] using (ms(k)) name "S" nooutput
    j = i(f, k)
    X[j] = x(f, k); N[j] = S_records; LO[j] = S_min; HI[j] = S_max
    Q1[j] = S_lo_quartile; MED[j] = S_median; Q3[j] = S_up_quartile
    print sprintf("%d keys: n=%d min=%.2f q1=%.2f median=%.2f q3=%.2f max=%.2f", \
                  k, N[j], LO[j], Q1[j], MED[j], Q3[j], HI[j])
  }
}

do for [j=1:5*F] { while (HI[j] > Y_MAX) { Y_MAX = Y_MAX + 20 } }
print sprintf("Vertical axis: 0 to %d ms", Y_MAX)

set samples 1000
set xrange [0:Y_MAX]
set yrange [0:1]
set table $density
plot for [f=1:F] for [k=1:5] CSV[f] using (ms(k)):(1.0 / N[i(f, k)]) smooth kdensity
unset table
set datafile separator whitespace
unset datafile columnheaders
unset datafile missing

# One closed outline per violin: up the right side, then down the left side. With
# two files, also a legend swatch for each (entries 5*F+1 and 5*F+2). The second
# file is hatched, so that the two are told apart without color. The hatching is
# drawn here because gnuplot's own patterns look different in PDF and PNG.
SHAPES = F == 1 ? 5 : 12
HATCH_STEP = 0.025 * Y_MAX    # ms between hatch lines
HATCH_SLOPE = 0.2333 * Y_MAX  # ms per x unit; about 45 degrees at this figure size
hatched(j) = F == 2 && (j == 12 || (j > 5 && j <= 10))
swatch_y(n) = Y_MAX * (1 - 0.054 * n)
SWATCH_HEIGHT = Y_MAX / 30.0
SWATCH_X = 0.6
$hatch << EOD
EOD
set print $outline
do for [j=1:SHAPES] {
  if (j <= 5*F) {
    center = X[j]; low = LO[j]; high = HI[j]
    stats $density index j-1 using 1:2 name "P" nooutput
    array Y[P_records]
    array W[P_records]
    stats $density index j-1 using (Y[$0+1] = $1, W[$0+1] = $2 / P_max_y * VIOLIN_WIDTH / 2, $1) name "D" nooutput
  } else {
    center = SWATCH_X; low = swatch_y(j - 5*F) - SWATCH_HEIGHT / 2; high = low + SWATCH_HEIGHT
    array Y[41]
    array W[41]
    do for [p=1:41] { Y[p] = low + (p - 1) * SWATCH_HEIGHT / 40; W[p] = 0.14 }
  }
  first = 0
  do for [p=1:|Y|] {
    if (Y[p] >= low && Y[p] <= high) {
      if (first == 0) { first = p }
      last = p
      print center + W[p], Y[p]
    }
  }
  do for [p=last:first:-1] { print center - W[p], Y[p] }
  print center + W[first], Y[first]
  print ""
  print ""

  if (hatched(j)) {
    set print $hatch append
    dy = Y[2] - Y[1]
    reach = HATCH_SLOPE * 0.2  # no shape is wider than 0.2 on either side
    do for [m=floor((low - reach) / HATCH_STEP):ceil((high + reach) / HATCH_STEP)] {
      c = m * HATCH_STEP
      from = first + floor((c - reach - Y[first]) / dy)
      to = first + ceil((c + reach - Y[first]) / dy)
      do for [p=(from < first ? first : from):(to > last ? last : to)] {
        dx = (c - Y[p]) / HATCH_SLOPE
        if (abs(dx) <= W[p]) { print center + dx, Y[p] } else { print "" }
      }
      print ""
    }
    set print $outline append
  }
}
unset print

unset key
if (F == 2) {
  do for [f=1:2] { set label f coils(CSV[f]) at SWATCH_X + 0.22, swatch_y(f) left }
}
set border 31 linewidth 1
set xrange [0.25:5.75]
set yrange [0:Y_MAX]
set xtics 1, 1, 5 mirror
set ytics 0, 20, Y_MAX mirror
set xlabel "Number of keys pressed"
set ylabel "Latency (ms)"
set boxwidth BOX_WIDTH absolute

HATCHES = F == 1 ? "" : \
  '$hatch using 1:2 with lines linecolor rgb "black" linewidth 0.5, ' . \
  'for [j=1:SHAPES] $outline index j-1 using 1:2 with lines linecolor rgb "black" linewidth 0.8,'

do for [type in "pdf png"] {
  if (type eq "pdf") {
    set terminal pdfcairo size 9cm, 7cm font "Arial,9" linewidth 1
  } else {
    set terminal pngcairo size 1080, 840 font "Arial,9" fontscale 2.8 linewidth 2.5
  }
  set output base . "." . type
  plot for [j=1:SHAPES] $outline index j-1 using 1:2 with filledcurves closed \
         fillstyle solid 1 noborder fillcolor rgb (hatched(j) ? "white" : "#bfbfbf"), \
       @HATCHES \
       N using (X[$1]):(Q1[$1]):(LO[$1]):(HI[$1]):(Q3[$1]) with candlesticks whiskerbars 2 \
         fillstyle solid 1 border rgb "black" fillcolor rgb "white" linecolor rgb "black" linewidth 1, \
       N using (X[$1] - BOX_WIDTH / 2):(MED[$1]):(BOX_WIDTH):(0) with vectors nohead \
         linecolor rgb "black" linewidth 2
  unset output
}
print "Saved " . base . ".pdf and .png"
