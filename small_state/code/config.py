# Cipher design generation flags

RandomCandidateGeneratorPrinting = False  # Set to True to print each generated transition matrix

# Gurobi model builder flags
GurobiExtraPrinting = False          # Verbose console prints during model build/solve
GurobiTrailOutputLogPrinting = True  # Write log/results/trail/lp files to output_dir
GurobiConsoleOutput = 0               # Gurobi's own OutputFlag (0=silent, 1=verbose)
GurobiAutoCompileLatexTrail = False   # Compile the LaTeX trail (.tex -> .pdf) via lualatex/pdflatex.
GurobiWriteTrailFiles = False         # Write the trail.txt + LaTeX (.tex) diagram on every
                                       # OPTIMAL solve. Independent of GurobiTrailOutputLogPrinting
                                       # (which still controls log/lp/results files) -- set this to
                                       # False to stop the flood of trail.txt/.tex files for every
                                       # ordinary candidate during a big search run (thousands of
                                       # solves), while still writing them where a caller explicitly
                                       # asks via build_and_solve(write_trail_files=True) -- e.g.
                                       # verify_top_k.py's final top-K re-verification always
                                       # requests them regardless of this flag.
