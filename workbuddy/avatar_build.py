from PIL import Image,ImageDraw
img=Image.new('RGB',(512,512),'#eaf0e5')
d=ImageDraw.Draw(img)
d.rounded_rectangle((48,48,464,464),84,fill='#184d41')
d.polygon([(122,218),(391,218),(361,347),(154,347)],fill='#eff5dc')
d.arc((162,132,350,310),180,360,'#eff5dc',18)
d.line([(209,278),(251,318),(313,257)],fill='#184d41',width=17,joint='curve')
d.rounded_rectangle((318,112,399,162),14,fill='#bcdf82')
img.save('avatars/expert.png', optimize=True)
