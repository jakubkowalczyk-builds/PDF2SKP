# encoding: utf-8
# sketchup/pdf2skp_importer.rb — legacy standalone entry
# Kept for manual load via Ruby Console: load "C:/.../sketchup/pdf2skp_importer.rb"
# For Extension Manager install use dist/pdf2sketchup.rbz (built from sketchup/pdf2sketchup.rb + sketchup/pdf2sketchup/main.rb)
# This file now just loads the canonical implementation.

begin
  # When sketchup/ is on the load path (RBZ install: Plugins/), require the extension
  require_relative 'pdf2sketchup/main'
rescue LoadError
  # Fallback: load by absolute path if require_relative fails (e.g. direct load from repo checkout)
  load File.join(File.dirname(__FILE__), 'pdf2sketchup', 'main.rb')
end
